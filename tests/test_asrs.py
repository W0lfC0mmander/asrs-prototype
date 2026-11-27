import csv, os, tempfile, unittest
from asrs import attendance, audit, auth, demo_data as dd, export, pipeline, policy, reference_store, workbench
from asrs import synthetic as syn
from asrs.constants import *

KOSH = auth.Actor("kosh", "instructor")


def sheet_for(tmp, sigs):
    return syn.make_sheet(dd.NAMES, sigs, os.path.join(tmp, "s.jpg"), seed=1)


class PolicyTests(unittest.TestCase):            # FR-5, FR-6, NFR-6
    def test_boundary(self):
        self.assertEqual(policy.classify(0.55, 0.55), AUTO_PRESENT)
        self.assertEqual(policy.classify(0.5499, 0.55), NEEDS_REVIEW)

    def test_classify_never_returns_absent(self):
        for s in [0, 0.1, 0.5, 0.99, 1.0]:
            self.assertIn(policy.classify(s, 0.55), {AUTO_PRESENT, NEEDS_REVIEW})

    def test_auto_absent_is_blocked_at_data_layer(self):
        conn = dd.build()
        for bad in (ABSENT, PRESENT_CONFIRMED):
            with self.assertRaises(attendance.PolicyViolation):
                attendance.write_status(conn, student_id="S000", section_id=dd.SECTION,
                                        session_date="d", status=bad, source="AUTO")
        self.assertEqual(attendance.get_attendance(conn, dd.SECTION, "d"), [])

    def test_threshold_change_needs_staff_and_is_logged(self):
        conn = dd.build()
        with self.assertRaises(PermissionError):
            policy.set_config(conn, auth.Actor("stu1", "student"), dd.SECTION, 0.1, "x")
        policy.set_config(conn, KOSH, dd.SECTION, 0.7, "x")
        self.assertEqual(policy.get_config(conn, dd.SECTION)[0], 0.7)
        self.assertTrue(any(e["event_type"] == "CONFIG_CHANGE" for e in audit.query_log(conn)))


class EnrollmentTests(unittest.TestCase):         # FR-9, FR-12
    def test_authz_and_versioning(self):
        conn = dd.build()
        img = syn.signature(1, 1)
        self.assertEqual(reference_store.enroll(conn, KOSH, "S000", img), 2)   # v1 from build()
        with self.assertRaises(PermissionError):
            reference_store.enroll(conn, auth.Actor("stu1", "student"), "S000", img)
        with self.assertRaises(PermissionError):
            reference_store.enroll(conn, None, "S000", img)
        denied = [e for e in audit.query_log(conn, student_id="S000") if '"DENIED"' in e["payload"]]
        self.assertEqual(len(denied), 2)


class AuditTests(unittest.TestCase):             # NFR-3
    def test_append_only(self):
        conn = dd.build()
        import sqlite3
        with self.assertRaises(sqlite3.DatabaseError):
            conn.execute("UPDATE audit_log SET actor='x'")
        with self.assertRaises(sqlite3.DatabaseError):
            conn.execute("DELETE FROM audit_log")


class IntakeTests(unittest.TestCase):            # FR-1, FR-2
    def test_rejects_unsupported_and_logs(self):
        conn = dd.build()
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "x.txt"); open(p, "w").write("hello")
            from asrs import intake
            with self.assertRaises(intake.IntakeError):
                pipeline.process_scan(conn, p, dd.SECTION, "d", "ta1")
        self.assertTrue(any(e["event_type"] == "UPLOAD_FAILED" for e in audit.query_log(conn)))

    def test_segments_every_row(self):
        from asrs import intake
        with tempfile.TemporaryDirectory() as t:
            g = intake.load_scan(sheet_for(t, [syn.signature(i, 1) for i in range(9)]))
            rows, _ = intake.segment(g)
        self.assertEqual(len(rows), 9)

    def test_pdf_accepted(self):
        from asrs import intake
        from PIL import Image
        with tempfile.TemporaryDirectory() as t:
            jpg = sheet_for(t, [syn.signature(i, 1) for i in range(9)])
            pdf = os.path.join(t, "s.pdf"); Image.open(jpg).save(pdf, resolution=200)
            rows, _ = intake.segment(intake.load_scan(pdf))
        self.assertEqual(len(rows), 9)


class EndToEnd(unittest.TestCase):               # Sequences 1 & 2, FR-7/8/10/11, NFR-6/7
    def setUp(self):
        self.conn = dd.build()
        self.tmp = tempfile.TemporaryDirectory()
        sigs = [syn.signature(i, 50_000 + i) for i in range(5)] + [
            syn.signature(3, 50_005), None, syn.signature(7, 50_007), syn.signature(8, 50_008)]
        self.res = pipeline.process_scan(self.conn, sheet_for(self.tmp.name, sigs), dd.SECTION, "d1", "ta1")
        self.out = {sid: o for _, sid, o in self.res["outcomes"]}

    def tearDown(self):
        self.tmp.cleanup()

    def test_sequence1_auto_present(self):
        for sid in ["S000", "S001", "S002", "S003", "S004", "S007"]:
            self.assertEqual(self.out[sid], AUTO_PRESENT, sid)
        rec = {r["student_id"]: r for r in attendance.get_attendance(self.conn, dd.SECTION, "d1")}
        self.assertEqual(rec["S000"]["status"], PRESENT_VERIFIED)
        self.assertEqual(rec["S000"]["decision_source"], "AUTO")

    def test_flagged_rows_have_no_status_and_no_absent(self):
        self.assertEqual(self.out["S005"], NEEDS_REVIEW)      # proxy signature
        self.assertEqual(self.out["S006"], NEEDS_REVIEW)      # blank
        self.assertEqual(self.out["S008"], NO_REFERENCE_ON_FILE)
        rec = {r["student_id"]: r for r in attendance.get_attendance(self.conn, dd.SECTION, "d1")}
        for sid in ["S005", "S006", "S008"]:
            self.assertNotIn(sid, rec)
        self.assertFalse(any(r["status"] == ABSENT for r in rec.values()))

    def test_sequence2_human_decision_is_audited(self):
        item = next(i for i in workbench.get_pending(self.conn, dd.SECTION) if i["student_id"] == "S005")
        d = workbench.get_item_detail(self.conn, item["item_id"])     # FR-7: scan + reference + score
        self.assertTrue(d["scan_png"] and d["reference_png"] and d["confidence"] is not None)
        with self.assertRaises(PermissionError):
            workbench.submit_decision(self.conn, item["item_id"], ABSENT, auth.Actor("stu1", "student"))
        workbench.submit_decision(self.conn, item["item_id"], ABSENT, auth.Actor("ta1", "ta"), "proxy")
        rec = {r["student_id"]: r for r in attendance.get_attendance(self.conn, dd.SECTION, "d1")}
        self.assertEqual(rec["S005"]["status"], ABSENT)
        self.assertEqual(rec["S005"]["reviewer_id"], "ta1")
        ev = [e for e in audit.query_log(self.conn, scan_id=self.res["scan_id"], student_id="S005")
              if e["event_type"] == "REVIEWER_DECISION"]
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["actor"], "ta1")
        with self.assertRaises(ValueError):                              # can't resolve twice
            workbench.submit_decision(self.conn, item["item_id"], ABSENT, auth.Actor("ta1", "ta"))

    def test_every_decision_has_an_audit_entry(self):
        logged = {e["student_id"] for e in audit.query_log(self.conn, scan_id=self.res["scan_id"])
                  if e["event_type"] == "AUTO_DECISION"}
        self.assertEqual(logged, {f"S{i:03d}" for i in range(9)})

    def test_instructor_override_of_auto_decision(self):       # NFR-7
        workbench.override_attendance(self.conn, student_id="S000", section_id=dd.SECTION, session_date="d1",
                                      final_status=ABSENT, reviewer=KOSH, note="dispute")
        rec = {r["student_id"]: r for r in attendance.get_attendance(self.conn, dd.SECTION, "d1")}
        self.assertEqual(rec["S000"]["decision_source"], "HUMAN")
        ev = audit.query_log(self.conn, student_id="S000")
        self.assertEqual(ev[-1]["event_type"], "REVIEWER_DECISION")
        self.assertIn("PRESENT_VERIFIED", ev[-1]["payload"])           # previous status retained

    def test_overdue_is_never_auto_resolved(self):
        from datetime import datetime, timedelta, timezone
        later = datetime.now(timezone.utc) + timedelta(days=30)
        pend = workbench.get_pending(self.conn, dd.SECTION, now=later)
        self.assertEqual(len(pend), 3)
        self.assertTrue(all(p["overdue"] for p in pend))
        self.assertFalse(any(r["status"] == ABSENT for r in attendance.get_attendance(self.conn, dd.SECTION, "d1")))

    def test_export_one_status_per_student(self):
        p = os.path.join(self.tmp.name, "e.csv")
        self.assertEqual(export.export_csv(self.conn, dd.SECTION, "d1", p), 9)
        rows = list(csv.DictReader(open(p)))
        self.assertEqual(len({r["student_id"] for r in rows}), 9)
        st = {r["student_id"]: r["status"] for r in rows}
        self.assertEqual(st["S000"], "Present")
        self.assertEqual(st["S005"], "PENDING_REVIEW")                 # not silently Absent


class WorkbenchInterface(unittest.TestCase):     # FR-11 via HTTP
    def test_http_fetch_and_decide(self):
        with tempfile.TemporaryDirectory() as t:
            dbp = os.path.join(t, "a.db"); conn = dd.build(dbp)
            sigs = [syn.signature(i, 50_000 + i) for i in range(5)] + [None] * 4
            pipeline.process_scan(conn, sheet_for(t, sigs), dd.SECTION, "d1", "ta1")
            from asrs.app import create_app
            c = create_app(dbp).test_client()
            items = c.get(f"/api/sections/{dd.SECTION}/pending").get_json()
            self.assertEqual(len(items), 4)
            iid = items[0]["item_id"]
            r = c.post(f"/api/review/{iid}/decision", json={"reviewer_id": "stu1", "final_status": ABSENT})
            self.assertEqual(r.status_code, 403)
            r = c.post(f"/api/review/{iid}/decision", json={"reviewer_id": "kosh", "final_status": ABSENT})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(len(c.get(f"/api/sections/{dd.SECTION}/pending").get_json()), 3)
            self.assertEqual(c.get(f"/review/{items[1]['item_id']}").status_code, 200)
            self.assertEqual(c.get(f"/review/{items[1]['item_id']}/scan.png").status_code, 200)


if __name__ == "__main__":
    unittest.main()
