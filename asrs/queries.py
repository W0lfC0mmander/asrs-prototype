"""Read-only queries that feed the web pages."""
from datetime import datetime, timezone
from . import workbench
from .constants import *

LABELS = {
    "AUTO": ("Verified present", "ok"),
    PRESENT_CONFIRMED: ("Present (confirmed by staff)", "ok"),
    ABSENT: ("Absent (marked by staff)", "bad"),
}
REASONS = {
    LOW_CONFIDENCE: "Signature does not clearly match",
    NO_REFERENCE_ON_FILE: "No reference signature on file",
    UNRESOLVED_ROW: "Could not tell whose row this is",
    PROCESSING_ERROR: "Processing error",
}


def classes(conn):
    out = []
    for c in conn.execute("SELECT section_id, threshold FROM section_config ORDER BY section_id"):
        sid = c["section_id"]
        one = lambda q, *a: conn.execute(q, a).fetchone()[0]
        out.append({"id": sid, "threshold": c["threshold"],
                    "students": one("SELECT COUNT(*) FROM students WHERE section_id=?", sid),
                    "references": one("SELECT COUNT(DISTINCT r.student_id) FROM reference_signatures r JOIN students s "
                                      "USING(student_id) WHERE s.section_id=?", sid),
                    "sessions": one("SELECT COUNT(DISTINCT session_date) FROM scans WHERE section_id=?", sid),
                    "pending": one("SELECT COUNT(*) FROM review_items WHERE section_id=? AND status='PENDING'", sid)})
    return out


def sessions(conn, section_id):
    out = []
    for r in conn.execute("SELECT session_date, COUNT(*) n_scans FROM scans WHERE section_id=? "
                          "GROUP BY session_date ORDER BY session_date DESC", (section_id,)):
        d = r["session_date"]
        one = lambda q, *a: conn.execute(q, a).fetchone()[0]
        out.append({"date": d, "scans": r["n_scans"],
                    "auto": one("SELECT COUNT(*) FROM attendance WHERE section_id=? AND session_date=? AND decision_source='AUTO'", section_id, d),
                    "human": one("SELECT COUNT(*) FROM attendance WHERE section_id=? AND session_date=? AND decision_source='HUMAN'", section_id, d),
                    "pending": one("SELECT COUNT(*) FROM review_items WHERE section_id=? AND session_date=? AND status='PENDING'", section_id, d)})
    return out


def roster(conn, section_id):
    rows = conn.execute(
        "SELECT s.student_id, s.name, (SELECT MAX(version) FROM reference_signatures r WHERE r.student_id=s.student_id) ref_v "
        "FROM students s WHERE s.section_id=? ORDER BY s.name", (section_id,))
    return [dict(r) for r in rows]


def session_rows(conn, section_id, date, threshold):
    """One entry per sheet row, with the current state of that row (auto / pending / resolved)."""
    out = []
    q = ("SELECT i.scan_id, i.row_index, i.ocr_name, i.outcome, i.confidence, i.page, rr.student_id, s.name "
         "FROM row_info i JOIN scans sc USING(scan_id) JOIN row_records rr ON rr.scan_id=i.scan_id AND rr.row_index=i.row_index "
         "LEFT JOIN students s ON s.student_id=rr.student_id WHERE sc.section_id=? AND sc.session_date=? "
         "ORDER BY sc.uploaded_at, i.page, i.row_index")
    for r in conn.execute(q, (section_id, date)):
        d = dict(r)
        d["band"] = workbench.confidence_band(d["confidence"], threshold) if d["confidence"] is not None else None
        item = conn.execute("SELECT item_id, status, reason FROM review_items WHERE scan_id=? AND row_index=?",
                            (d["scan_id"], d["row_index"])).fetchone()
        att = conn.execute("SELECT status, decision_source FROM attendance WHERE student_id=? AND section_id=? AND session_date=?",
                           (d["student_id"], section_id, date)).fetchone() if d["student_id"] else None
        d["item_id"] = item["item_id"] if item else None
        d["detail"] = None
        if d["outcome"] == "SKIPPED_EXISTING_RECORD":
            d["state"], d["label"], d["kind"] = "duplicate", "Duplicate row", "muted"
            d["detail"] = "This student was already recorded from another row."
        elif item and item["status"] == "PENDING":
            d["state"], d["kind"] = "pending", "warn"
            d["label"] = "Needs review"
            d["detail"] = REASONS.get(item["reason"], item["reason"])
            if item["reason"] == LOW_CONFIDENCE and (d["confidence"] or 0) == 0:
                d["detail"] = "No signature found in this row"
        elif item and att:
            d["state"] = "resolved"; d["label"], d["kind"] = LABELS.get(att["status"], (att["status"], "muted"))
        elif att:
            d["state"] = "auto"; d["label"], d["kind"] = LABELS["AUTO"]
        else:
            d["state"], d["label"], d["kind"] = "other", d["outcome"], "muted"
        d["label_short"] = d["label"]
        out.append(d)
    return out


def not_on_sheet(conn, section_id, date):
    """Roster students with no record and nothing pending for this date: a person must decide."""
    q = ("SELECT s.student_id, s.name FROM students s WHERE s.section_id=? "
         "AND NOT EXISTS (SELECT 1 FROM attendance a WHERE a.student_id=s.student_id AND a.section_id=s.section_id AND a.session_date=?) "
         "AND NOT EXISTS (SELECT 1 FROM review_items r WHERE r.student_id=s.student_id AND r.section_id=s.section_id "
         "AND r.session_date=? AND r.status='PENDING') ORDER BY s.name")
    return [dict(r) for r in conn.execute(q, (section_id, date, date))]


def audit_view(conn, student_id=None, event_type=None, limit=300):
    sql, args = "SELECT a.*, s.name FROM audit_log a LEFT JOIN students s ON s.student_id=a.student_id WHERE 1=1", []
    if student_id:
        sql += " AND a.student_id=?"; args.append(student_id)
    if event_type:
        sql += " AND a.event_type=?"; args.append(event_type)
    return [dict(r) for r in conn.execute(sql + " ORDER BY a.entry_id DESC LIMIT ?", args + [limit])]
