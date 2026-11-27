"""Attendance Record Store. The ONLY code path that writes a status, and it always
writes the audit entry in the same transaction (Section 7.4). Enforces NFR-6 here,
at the data layer, so no caller can bypass it."""
from . import audit
from .constants import *
from .db import now_iso


class PolicyViolation(Exception):
    pass


class AttendanceExists(Exception):
    pass


def write_status(conn, *, student_id, section_id, session_date, status, source,
                 confidence=None, reviewer_id=None, scan_id=None, row_index=None, note=None,
                 in_txn=None):
    if status not in ALL_STATUSES:
        raise ValueError(f"unknown status {status!r}")
    if source == "AUTO" and status not in AUTO_ALLOWED:
        raise PolicyViolation("NFR-6: the system may only auto-assign PRESENT_VERIFIED")
    if source == "HUMAN" and (status not in HUMAN_ALLOWED or not reviewer_id):
        raise PolicyViolation("human decisions need a reviewer id and a human-allowed status")
    if source not in ("AUTO", "HUMAN"):
        raise ValueError("source must be AUTO or HUMAN")
    prev = conn.execute("SELECT status FROM attendance WHERE student_id=? AND section_id=? AND session_date=?",
                        (student_id, section_id, session_date)).fetchone()
    if source == "AUTO" and prev:
        raise AttendanceExists(f"{student_id} already has a record for {session_date}")
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO attendance VALUES(?,?,?,?,?,?,?,?)",
            (student_id, section_id, session_date, status, source, confidence, reviewer_id, now_iso()))
        audit.log(conn, "AUTO_DECISION" if source == "AUTO" else "REVIEWER_DECISION",
                  "system" if source == "AUTO" else reviewer_id,
                  {"outcome": status, "confidence": confidence, "note": note,
                   "previous_status": prev["status"] if prev else None,
                   "section_id": section_id, "session_date": session_date},
                  scan_id=scan_id, row_index=row_index, student_id=student_id)
        if in_txn:
            in_txn()          # extra writes that must commit atomically with the status


def get_attendance(conn, section_id, session_date):
    return [dict(r) for r in conn.execute(
        "SELECT * FROM attendance WHERE section_id=? AND session_date=? ORDER BY student_id",
        (section_id, session_date))]
