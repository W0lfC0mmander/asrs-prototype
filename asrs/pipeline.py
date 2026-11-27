"""Wires the components: Intake -> Matcher -> Policy Engine -> (Workbench | Attendance)."""
import uuid
import cv2
from . import intake, matcher, policy, reference_store
from .constants import *
from .db import now_iso
from . import audit

MAX_RETRIES = 3


def _png(gray):
    return cv2.imencode(".png", gray)[1].tobytes()


def process_scan(conn, path, section_id, session_date, uploaded_by):
    """Returns {scan_id, outcomes: [(row_index, student_id, outcome)]}."""
    try:
        gray = intake.load_scan(path)
        rows, col = intake.segment(gray)
    except intake.IntakeError as e:
        with conn:
            audit.log(conn, "UPLOAD_FAILED", uploaded_by, {"file": str(path), "error": str(e)})
        raise
    roster = [dict(r) for r in conn.execute(
        "SELECT student_id FROM students WHERE section_id=? ORDER BY roster_pos", (section_id,))]
    scan_id = uuid.uuid4().hex[:12]
    with conn:
        conn.execute("INSERT INTO scans VALUES(?,?,?,?,?,?)",
                     (scan_id, section_id, session_date, str(path), uploaded_by, now_iso()))
    cells = intake.crops(gray, rows, col)
    outcomes = []
    for i in range(max(len(roster), len(cells))):
        sid = roster[i]["student_id"] if i < len(roster) else None
        crop = cells[i] if i < len(cells) else None
        with conn:
            conn.execute("INSERT INTO row_records VALUES(?,?,?,?,?)",
                         (scan_id, i, sid, _png(crop) if crop is not None else None, None))
        common = dict(scan_id=scan_id, row_index=i, student_id=sid, section_id=section_id,
                      session_date=session_date)
        if sid is None or crop is None:                      # sheet/roster mismatch: surface, never skip
            policy.route_to_review(conn, reason=UNRESOLVED_ROW, **common)
            outcomes.append((i, sid, UNRESOLVED_ROW)); continue
        ref, ref_v = reference_store.get_reference(conn, sid)
        if ref is None:
            policy.route_to_review(conn, reason=NO_REFERENCE_ON_FILE, **common)
            outcomes.append((i, sid, NO_REFERENCE_ON_FILE)); continue
        score = None
        for _ in range(MAX_RETRIES):
            try:
                score = matcher.score(crop, ref); break
            except Exception:
                continue
        if score is None:
            policy.route_to_review(conn, reason=PROCESSING_ERROR, reference_version=ref_v, **common)
            outcomes.append((i, sid, PROCESSING_ERROR)); continue
        with conn:
            conn.execute("INSERT INTO match_records VALUES(?,?,?,?,?,?,?)",
                         (scan_id, i, sid, score, matcher.MODEL_VERSION, ref_v, now_iso()))
        outcome = policy.apply(conn, score=score, reference_version=ref_v, **common)
        outcomes.append((i, sid, outcome))
    return {"scan_id": scan_id, "outcomes": outcomes}
