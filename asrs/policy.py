"""Decision Policy Engine (FR-5, FR-6, NFR-6). Highest-priority control (Section 8.2).
`classify` is a pure function: it can only return AUTO_PRESENT or NEEDS_REVIEW,
so there is no code path from a score to an automatic absence."""
from . import attendance, audit, workbench
from .auth import require_staff
from .constants import *


def classify(score, threshold):
    return AUTO_PRESENT if score >= threshold else NEEDS_REVIEW


def get_config(conn, section_id):
    row = conn.execute("SELECT threshold, model_version FROM section_config WHERE section_id=?",
                       (section_id,)).fetchone()
    if row is None:
        raise KeyError(f"no policy configuration for section {section_id!r}")
    return row["threshold"], row["model_version"]


def set_config(conn, actor, section_id, threshold, model_version):
    require_staff(actor)
    with conn:
        conn.execute("INSERT OR REPLACE INTO section_config VALUES(?,?,?)", (section_id, threshold, model_version))
        audit.log(conn, "CONFIG_CHANGE", actor.user_id,
                  {"section_id": section_id, "threshold": threshold, "model_version": model_version})


def apply(conn, *, scan_id, row_index, student_id, section_id, session_date, score, reference_version):
    threshold, _ = get_config(conn, section_id)
    outcome = classify(score, threshold)
    if outcome == AUTO_PRESENT:
        try:
            attendance.write_status(conn, student_id=student_id, section_id=section_id,
                                    session_date=session_date, status=PRESENT_VERIFIED, source="AUTO",
                                    confidence=score, scan_id=scan_id, row_index=row_index)
        except attendance.AttendanceExists:
            with conn:
                audit.log(conn, "AUTO_DECISION", "system", {"outcome": "SKIPPED_EXISTING_RECORD", "confidence": score},
                          scan_id=scan_id, row_index=row_index, student_id=student_id)
            return "SKIPPED_EXISTING_RECORD"
    else:
        route_to_review(conn, scan_id=scan_id, row_index=row_index, student_id=student_id,
                        section_id=section_id, session_date=session_date, reason=LOW_CONFIDENCE,
                        confidence=score, reference_version=reference_version, threshold=threshold)
    return outcome


def route_to_review(conn, *, scan_id, row_index, student_id, section_id, session_date, reason,
                    confidence=None, reference_version=None, threshold=None):
    """Hold a row unresolved. Never records a present/absent value (FR-6)."""
    with conn:
        workbench.enqueue(conn, scan_id=scan_id, row_index=row_index, student_id=student_id,
                          section_id=section_id, session_date=session_date, reason=reason,
                          confidence=confidence, reference_version=reference_version)
        audit.log(conn, "AUTO_DECISION", "system",
                  {"outcome": NEEDS_REVIEW, "reason": reason, "confidence": confidence, "threshold": threshold},
                  scan_id=scan_id, row_index=row_index, student_id=student_id)
