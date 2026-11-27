"""Export / Integration Adapter (FR-10). Unresolved students are exported as
PENDING_REVIEW, never silently as Absent."""
import csv
from .constants import *

LABEL = {PRESENT_VERIFIED: "Present", PRESENT_CONFIRMED: "Present", ABSENT: "Absent"}


def export_csv(conn, section_id, session_date, out_path):
    att = {r["student_id"]: r for r in conn.execute(
        "SELECT * FROM attendance WHERE section_id=? AND session_date=?", (section_id, session_date))}
    pending = {r["student_id"] for r in conn.execute(
        "SELECT student_id FROM review_items WHERE section_id=? AND session_date=? AND status='PENDING'",
        (section_id, session_date))}
    n = 0
    with open(out_path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["student_id", "name", "section_id", "session_date", "status", "decision_source", "reviewer_id"])
        for s in conn.execute("SELECT * FROM students WHERE section_id=? ORDER BY roster_pos", (section_id,)):
            a = att.get(s["student_id"])
            if a:
                status, src, rev = LABEL[a["status"]], a["decision_source"], a["reviewer_id"] or ""
            elif s["student_id"] in pending:
                status, src, rev = "PENDING_REVIEW", "", ""
            else:
                status, src, rev = "NOT_PROCESSED", "", ""
            w.writerow([s["student_id"], s["name"], section_id, session_date, status, src, rev]); n += 1
    return n
