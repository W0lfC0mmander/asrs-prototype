"""Run ONE real sign-in sheet through the full ASRS pipeline (policy engine, review queue, audit log).

    python run_real_sheet.py --reference first_week.pdf --sheet later_week.pdf --threshold 0.77 [--cache DIR]

References come from the first-week sheet (FR-9). Prints aggregate outcomes only (no names/Z-Numbers).
Real sheets are education records: keep them and any database this creates out of the repository.
"""
import argparse, collections, json
import cv2
from asrs import attendance, audit, auth, identity, matcher, policy, reference_store, workbench
from asrs.constants import *
from asrs.db import connect
from evaluate_real import load_rows

SECTION = "REAL-DEMO"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reference", required=True)
    ap.add_argument("--sheet", required=True)
    ap.add_argument("--threshold", type=float, default=0.77)
    ap.add_argument("--cache")
    a = ap.parse_args()

    ref_d, sheet_d = load_rows(a.reference, a.cache), load_rows(a.sheet, a.cache)
    roster = identity.Roster(ref_d["rows"] + sheet_d["rows"])
    conn = connect(":memory:")
    with conn:
        conn.executemany("INSERT INTO users VALUES(?,?,?)", [("kosh", "Instructor", "instructor"), ("ta1", "TA", "ta")])
    kosh = auth.get_actor(conn, "kosh")
    policy.set_config(conn, kosh, SECTION, a.threshold, matcher.MODEL_VERSION)

    enrolled = set()
    for r in ref_d["rows"]:
        sid = roster.resolve(r)
        if sid and sid not in enrolled and matcher._normalise(r["sig"])[0] is not None:
            reference_store.enroll(conn, kosh, sid, r["sig"]); enrolled.add(sid)
    print(f"enrolled {len(enrolled)} reference signatures")

    date = sheet_d["rows"][0]["date"]
    outcomes = collections.Counter()
    for i, r in enumerate(sheet_d["rows"]):
        sid = roster.resolve(r)
        common = dict(scan_id="real-sheet", row_index=i, student_id=sid, section_id=SECTION, session_date=date)
        with conn:
            conn.execute("INSERT INTO row_records VALUES(?,?,?,?,?)",
                         ("real-sheet", i, sid, cv2.imencode(".png", r["sig"])[1].tobytes(), None))
        if sid is None:
            policy.route_to_review(conn, reason=UNRESOLVED_ROW, **common); outcomes[UNRESOLVED_ROW] += 1; continue
        ref, ver = reference_store.get_reference(conn, sid)
        if ref is None:
            policy.route_to_review(conn, reason=NO_REFERENCE_ON_FILE, **common); outcomes[NO_REFERENCE_ON_FILE] += 1; continue
        score = matcher.score(r["sig"], ref)
        outcomes[policy.apply(conn, score=score, reference_version=ver, **common)] += 1

    print(f"rows processed: {len(sheet_d['rows'])}")
    for k, v in sorted(outcomes.items()):
        print(f"  {k}: {v}")
    att = attendance.get_attendance(conn, SECTION, date)
    print(f"attendance records written automatically: {len(att)} "
          f"(statuses: {sorted({x['status'] for x in att})}); ABSENT written by the system: "
          f"{sum(x['status'] == ABSENT for x in att)}")
    print(f"items waiting in the review queue: {len(workbench.get_pending(conn, SECTION))}")
    ev = collections.Counter(e["event_type"] for e in audit.query_log(conn))
    print(f"audit entries by type: {dict(ev)}")
    try:                                              # the data-layer guard still holds on real data
        attendance.write_status(conn, student_id="X", section_id=SECTION, session_date=date,
                                status=ABSENT, source="AUTO")
    except attendance.PolicyViolation:
        print("auto-ABSENT attempt correctly refused (NFR-6)")


if __name__ == "__main__":
    main()
