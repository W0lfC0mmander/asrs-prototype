import csv, io, os, re, tempfile, unittest
from asrs import attendance, audit, db, demo_data as dd
from asrs import synthetic as syn
from asrs.app import create_app
from asrs.constants import *


def multipart(**kw):
    return dict(data=kw, content_type="multipart/form-data")


class WebFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        t = cls.tmp.name
        cls.ref = syn.make_sheet(dd.NAMES, [syn.signature(i, 10_000 + i) for i in range(9)], os.path.join(t, "ref.jpg"), seed=1)
        cls.week = syn.make_sheet(dd.NAMES[:8], [syn.signature(i, 50_000 + i) for i in range(5)] + [
            syn.signature(3, 50_005), None, syn.signature(7, 50_007)], os.path.join(t, "wk.jpg"), seed=2)
        cls.db = os.path.join(t, "a.db")
        cls.app = create_app(db_path=cls.db, data_dir=t, sync_jobs=True)
        cls.c = cls.app.test_client()
        r = cls.c.post("/classes/new", **multipart(name="TEST", threshold="0.55", sheet=(open(cls.ref, "rb"), "ref.jpg")))
        assert r.status_code == 302
        r = cls.c.post("/classes/TEST/upload", **multipart(session_date="2026-11-03", sheet=(open(cls.week, "rb"), "wk.jpg")))
        cls.job = r.headers["Location"].split("/")[-1]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def conn(self):
        return db.connect(self.db)

    def test_job_finished_and_pages_render(self):
        self.assertEqual(self.c.get(f"/jobs/{self.job}.json").get_json()["status"], "done")
        for url in ["/", "/classes/TEST", "/classes/TEST/sessions/2026-11-03", "/audit", "/sections/TEST/review"]:
            self.assertEqual(self.c.get(url).status_code, 200, url)

    def test_roster_and_references_built_from_first_sheet(self):
        c = self.conn()
        self.assertEqual(c.execute("SELECT COUNT(*) FROM students").fetchone()[0], 9)
        self.assertEqual(c.execute("SELECT COUNT(DISTINCT student_id) FROM reference_signatures").fetchone()[0], 9)

    def test_results_and_safety_rules(self):
        html = self.c.get("/classes/TEST/sessions/2026-11-03").get_data(as_text=True)
        self.assertEqual(html.count('data-state="auto"'), 6)             # 8 names on the sheet; the proxy and blank rows are held
        self.assertEqual(html.count('data-state="pending"'), 2)
        self.assertIn("Needs review", html)
        rows = attendance.get_attendance(self.conn(), "TEST", "2026-11-03")
        self.assertEqual({r["status"] for r in rows if r["decision_source"] == "AUTO"}, {PRESENT_VERIFIED})
        self.assertFalse(any(r["status"] == ABSENT for r in rows if r["decision_source"] == "AUTO"))

    def test_student_not_on_sheet_needs_a_person(self):
        html = self.c.get("/classes/TEST/sessions/2026-11-03").get_data(as_text=True)
        self.assertIn("not found on this sheet", html)
        sid = self.conn().execute("SELECT student_id FROM students WHERE name LIKE 'Ivan%'").fetchone()[0]
        self.assertFalse(any(r["student_id"] == sid for r in attendance.get_attendance(self.conn(), "TEST", "2026-11-03")))
        r = self.c.post("/classes/TEST/sessions/2026-11-03/decide", data={"student_id": sid, "final_status": ABSENT})
        self.assertEqual(r.status_code, 302)
        rec = [x for x in attendance.get_attendance(self.conn(), "TEST", "2026-11-03") if x["student_id"] == sid][0]
        self.assertEqual((rec["status"], rec["decision_source"]), (ABSENT, "HUMAN"))

    def test_review_flow_and_export(self):
        c = self.conn()
        item = c.execute("SELECT item_id FROM review_items WHERE status='PENDING' ORDER BY item_id").fetchone()[0]
        self.assertEqual(self.c.get(f"/review/{item}").status_code, 200)
        r = self.c.post(f"/review/{item}/decision", data={"final_status": PRESENT_CONFIRMED})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.conn().execute("SELECT status FROM review_items WHERE item_id=?", (item,)).fetchone()[0], "RESOLVED")
        resp = self.c.get("/classes/TEST/sessions/2026-11-03/export.csv")
        self.assertEqual(resp.status_code, 200)
        rows = list(csv.DictReader(io.StringIO(resp.get_data(as_text=True))))
        self.assertEqual(len(rows), 9)
        self.assertTrue(any(e["event_type"] == "EXPORT" for e in audit.query_log(self.conn())))

    def test_canvas_and_excel_exports(self):
        import openpyxl
        resp = self.c.get("/classes/TEST/sessions/2026-11-03/export-canvas.csv")
        self.assertEqual(resp.status_code, 200)
        rows = list(csv.reader(io.StringIO(resp.get_data(as_text=True).lstrip("\ufeff"))))
        self.assertEqual(rows[0][:5], ["Student", "ID", "SIS User ID", "SIS Login ID", "Section"])
        self.assertIn("Attendance 2026-11-03", rows[0][5])
        self.assertEqual(rows[1][0].strip(), "Points Possible")
        grades = [r[5] for r in rows[2:]]
        self.assertEqual(len(grades), 9)
        self.assertTrue(set(grades) <= {"1", "0", ""})
        pending = self.conn().execute("SELECT COUNT(*) FROM review_items WHERE status='PENDING'").fetchone()[0]
        self.assertGreaterEqual(grades.count(""), pending)        # unreviewed students are blank, not zero
        resp = self.c.get("/classes/TEST/sessions/2026-11-03/export.xlsx")
        self.assertEqual(resp.status_code, 200)
        ws = openpyxl.load_workbook(io.BytesIO(resp.get_data())).active
        self.assertEqual(ws.max_row, 10)
        self.assertEqual(ws["E1"].value, "Status")
        fmts = {e["details"] if isinstance(e, dict) and "details" in e else str(e) for e in audit.query_log(self.conn())}
        self.assertTrue(any("canvas-csv" in f for f in fmts) and any("xlsx" in f for f in fmts))

    def test_student_role_cannot_decide(self):
        c = self.conn()
        with c:
            c.execute("INSERT OR IGNORE INTO users VALUES('stu9','Some Student','student')")
        pend = c.execute("SELECT item_id FROM review_items WHERE status='PENDING'").fetchall()
        self.assertTrue(pend)
        cl = self.app.test_client(); cl.set_cookie("asrs_user", "stu9")
        r = cl.post(f"/review/{pend[0][0]}/decision", data={"final_status": ABSENT})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.conn().execute("SELECT status FROM review_items WHERE item_id=?", (pend[0][0],)).fetchone()[0], "PENDING")


class WebErrors(unittest.TestCase):
    def test_bad_upload_shows_a_clear_error(self):
        with tempfile.TemporaryDirectory() as t:
            app = create_app(db_path=os.path.join(t, "a.db"), data_dir=t, sync_jobs=True); c = app.test_client()
            c.post("/classes/new", **multipart(name="X", threshold="0.7"))
            r = c.post("/classes/X/upload", **multipart(session_date="2026-11-03", sheet=(io.BytesIO(b"hello"), "notes.txt")))
            j = c.get(r.headers["Location"].replace("/jobs/", "/jobs/") + ".json").get_json()
            self.assertEqual(j["status"], "error")
            self.assertIn("PDF or JPEG", j["error"])
            self.assertEqual(c.get("/classes/nope").status_code, 404)
            self.assertEqual(c.get("/jobs/nope").status_code, 404)

    def test_invalid_threshold_and_date_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            app = create_app(db_path=os.path.join(t, "a.db"), data_dir=t, sync_jobs=True); c = app.test_client()
            r = c.post("/classes/new", data={"name": "X", "threshold": "7"})
            self.assertIn("/classes/new", r.headers["Location"])
            c.post("/classes/new", data={"name": "X", "threshold": "0.7"})
            r = c.post("/classes/X/upload", **multipart(session_date="soon", sheet=(io.BytesIO(b"x"), "a.jpg")))
            self.assertIn("/classes/X", r.headers["Location"])


if __name__ == "__main__":
    unittest.main()
