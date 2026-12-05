"""Export / Integration Adapter (FR-10). Unresolved students are exported as
PENDING_REVIEW, never silently as Absent."""
import csv
import re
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


def _rows(conn, section_id, session_date):
    """[(student_id, name, status_label, decision_source, reviewer_id)] in roster order."""
    att = {r["student_id"]: r for r in conn.execute(
        "SELECT * FROM attendance WHERE section_id=? AND session_date=?", (section_id, session_date))}
    pending = {r["student_id"] for r in conn.execute(
        "SELECT student_id FROM review_items WHERE section_id=? AND session_date=? AND status='PENDING'",
        (section_id, session_date))}
    out = []
    for s in conn.execute("SELECT * FROM students WHERE section_id=? ORDER BY roster_pos", (section_id,)):
        a = att.get(s["student_id"])
        if a:
            out.append((s["student_id"], s["name"], LABEL[a["status"]], a["decision_source"], a["reviewer_id"] or ""))
        elif s["student_id"] in pending:
            out.append((s["student_id"], s["name"], "PENDING_REVIEW", "", ""))
        else:
            out.append((s["student_id"], s["name"], "NOT_PROCESSED", "", ""))
    return out


def _z(student_id):
    return student_id if re.fullmatch(r"Z\d{8}", student_id or "") else ""


def export_canvas_csv(conn, section_id, session_date, out_path, points=1):
    """Canvas gradebook-import CSV (Gradebook > Import).

    Columns follow Canvas's template: Student, ID, SIS User ID, SIS Login ID, Section, <assignment>.
    Canvas matches rows by ID / SIS User ID / SIS Login ID, so the Z-Number goes in "SIS User ID";
    if your school stores the Z-Number as the SIS Login ID instead, move that column before importing.
    Present = `points`, Absent = 0. PENDING_REVIEW and NOT_PROCESSED are left BLANK, which Canvas
    treats as "no change" -- an unreviewed student is never imported as a zero (NFR-6).
    Create an assignment named exactly like the header (e.g. "Attendance 2026-09-29") in Canvas first.
    """
    header = f"Attendance {session_date} ({points} points possible)"
    n = 0
    with open(out_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Student", "ID", "SIS User ID", "SIS Login ID", "Section", header])
        w.writerow(["    Points Possible", "", "", "", "", points])
        for sid, name, status, _src, _rev in _rows(conn, section_id, session_date):
            grade = points if status == "Present" else 0 if status == "Absent" else ""
            w.writerow([name, "", _z(sid), "", section_id, grade]); n += 1
    return n


def export_xlsx(conn, section_id, session_date, out_path):
    """Excel workbook: the attendance list (coloured by status) plus a one-line summary per status."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    rows = _rows(conn, section_id, session_date)
    wb = Workbook()
    ws = wb.active
    ws.title = "Attendance"
    ws.append(["Z-Number", "Name", "Section", "Date", "Status", "Decided by", "Reviewer"])
    for c in ws[1]:
        c.font = Font(bold=True)
    fills = {"Present": "D9F2E3", "Absent": "F8D7DA", "PENDING_REVIEW": "FFF3CD", "NOT_PROCESSED": "E9ECEF"}
    for sid, name, status, src, rev in rows:
        ws.append([_z(sid), name, section_id, session_date, status,
                   {"AUTO": "Automatic", "HUMAN": "Staff"}.get(src, ""), rev])
        ws.cell(ws.max_row, 5).fill = PatternFill("solid", fgColor=fills[status])
    for col, width in zip("ABCDEFG", (13, 30, 12, 12, 17, 12, 14)):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "A2"
    sm = wb.create_sheet("Summary")
    sm.append(["Status", "Students"]); sm["A1"].font = sm["B1"].font = Font(bold=True)
    for st in ("Present", "Absent", "PENDING_REVIEW", "NOT_PROCESSED"):
        sm.append([st, f'=COUNTIF(Attendance!E:E,"{st}")'])
    sm.column_dimensions["A"].width = 20
    wb.save(out_path)
    return len(rows)
