"""Decision Review Workbench: review queue + interface the Review UI calls (FR-7, FR-8, FR-11).
The UI talks only to these functions, never to the tables directly."""
from datetime import datetime, timedelta, timezone
from . import attendance, reference_store
from .auth import require_staff
from .constants import *
from .db import now_iso

OVERDUE_DAYS = 5
CLOSE_CALL_MARGIN = 0.10


def enqueue(conn, *, scan_id, row_index, student_id, section_id, session_date, reason,
            confidence=None, reference_version=None):
    cur = conn.execute(
        "INSERT INTO review_items(scan_id,row_index,student_id,section_id,session_date,reason,confidence,"
        "reference_version,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (scan_id, row_index, student_id, section_id, session_date, reason, confidence,
         reference_version, now_iso()))
    return cur.lastrowid


def confidence_band(confidence, threshold):
    """Plain-language band for non-technical reviewers (NFR-4)."""
    if confidence is None:
        return "Not scored"
    if confidence >= threshold:
        return "High"
    return "Close call" if confidence >= threshold - CLOSE_CALL_MARGIN else "Low"


def get_pending(conn, section_id, now=None):
    now = now or datetime.now(timezone.utc)
    thr = conn.execute("SELECT threshold FROM section_config WHERE section_id=?", (section_id,)).fetchone()
    thr = thr["threshold"] if thr else 1.0
    out = []
    for r in conn.execute("SELECT r.*, s.name FROM review_items r LEFT JOIN students s USING(student_id)"
                          " WHERE r.section_id=? AND r.status='PENDING' ORDER BY r.item_id", (section_id,)):
        d = dict(r)
        d["band"] = confidence_band(d["confidence"], thr)
        d["overdue"] = now - datetime.fromisoformat(d["created_at"]) > timedelta(days=OVERDUE_DAYS)
        out.append(d)
    return sorted(out, key=lambda d: not d["overdue"])      # overdue first; never auto-resolved


def get_item_detail(conn, item_id):
    """Everything FR-7 needs on one screen: scan crop, reference, score."""
    it = conn.execute("SELECT * FROM review_items WHERE item_id=?", (item_id,)).fetchone()
    if it is None:
        raise KeyError(item_id)
    d = dict(it)
    crop = conn.execute("SELECT crop FROM row_records WHERE scan_id=? AND row_index=?",
                        (it["scan_id"], it["row_index"])).fetchone()
    d["scan_png"] = crop["crop"] if crop else None
    disp = conn.execute("SELECT png FROM display_images WHERE kind='row' AND key1=? AND key2=?",
                        (it["scan_id"], it["row_index"])).fetchone()
    if disp:
        d["scan_png"] = disp["png"]                      # people see the padded crop; scoring used the tight one
    ref = conn.execute("SELECT image FROM reference_signatures WHERE student_id=? AND version=?",
                       (it["student_id"], it["reference_version"])).fetchone() if it["reference_version"] else None
    d["reference_png"] = ref["image"] if ref else None
    rdisp = conn.execute("SELECT png FROM display_images WHERE kind='ref' AND key1=? AND key2=?",
                         (it["student_id"], it["reference_version"])).fetchone() if it["reference_version"] else None
    if rdisp:
        d["reference_png"] = rdisp["png"]
    return d


def submit_decision(conn, item_id, final_status, reviewer, note=None):
    require_staff(reviewer)
    if final_status not in HUMAN_ALLOWED:
        raise ValueError(f"final_status must be one of {sorted(HUMAN_ALLOWED)}")
    it = conn.execute("SELECT * FROM review_items WHERE item_id=?", (item_id,)).fetchone()
    if it is None:
        raise KeyError(item_id)
    if it["status"] != "PENDING":
        raise ValueError("item already resolved")
    if not it["student_id"]:
        raise ValueError("UNRESOLVED_ROW: assign a student before deciding")
    attendance.write_status(conn, student_id=it["student_id"], section_id=it["section_id"],
                            session_date=it["session_date"], status=final_status, source="HUMAN",
                            confidence=it["confidence"], reviewer_id=reviewer.user_id,
                            scan_id=it["scan_id"], row_index=it["row_index"], note=note,
                            in_txn=lambda: conn.execute(
                                "UPDATE review_items SET status='RESOLVED', resolved_at=? WHERE item_id=?",
                                (now_iso(), item_id)))


def override_attendance(conn, *, student_id, section_id, session_date, final_status, reviewer, note=None):
    """NFR-7: staff can override ANY existing determination, including auto ones."""
    require_staff(reviewer)
    attendance.write_status(conn, student_id=student_id, section_id=section_id, session_date=session_date,
                            status=final_status, source="HUMAN", reviewer_id=reviewer.user_id, note=note)
