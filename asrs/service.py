"""Use-cases behind the web UI: set up a class from a first-week sheet, process a later sheet.

Both work on REAL photographed sheets (photoscan + identity). Same safety rules as the rest of the
system: a row the program cannot identify or score is held for a person, never guessed at, and
the only status the system writes itself is PRESENT_VERIFIED.
"""
import difflib
import re
import subprocess
import uuid

import cv2
import numpy as np

from . import audit, identity, matcher, photoscan, policy, reference_store
from .auth import require_staff
from .constants import *
from .db import now_iso


class UploadError(ValueError):
    """The uploaded file cannot be used; the message is shown to the person."""


def load_pages(path):
    """PDF or JPEG -> list of grayscale page images. Scanned PDFs embed images at 72 ppi and
    are huge in 'points', so 72 dpi is native; ordinary letter-size PDFs get 200 dpi."""
    with open(path, "rb") as f:
        head = f.read(8)
    if head.startswith(b"\xff\xd8\xff"):
        img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        if img is None:
            raise UploadError("That JPEG could not be read.")
        return [img]
    if not head.startswith(b"%PDF"):
        raise UploadError("Please upload a PDF or JPEG scan of the sign-in sheet.")
    from pdf2image import convert_from_path, pdfinfo_from_path
    try:
        width_pts = float(re.search(r"([\d.]+) x", pdfinfo_from_path(str(path))["Page size"]).group(1))
        pages = convert_from_path(str(path), dpi=72 if width_pts > 1200 else 200)
    except Exception as e:
        raise UploadError("That PDF could not be opened.") from e
    if not pages:
        raise UploadError("That PDF has no pages.")
    return [cv2.cvtColor(np.array(p.convert("RGB")), cv2.COLOR_RGB2GRAY) for p in pages]


def _read_pages(pages, progress, label):
    rows, skipped = [], []
    for i, g in enumerate(pages):
        if progress:
            progress(i / len(pages), f"{label}: reading page {i + 1} of {len(pages)}")
        r = photoscan.analyse_page(g)
        if not r["ok"]:
            skipped.append(i + 1)
            continue
        rows += [dict(row, page=i + 1) for row in r["rows"]]
    return rows, skipped


def _has_ink(crop):
    return matcher._normalise(crop)[0] is not None


def _png(gray):
    return cv2.imencode(".png", gray)[1].tobytes()


def _display_name(text):
    return identity.clean_name(text).title()


# ---- classes -------------------------------------------------------------------------------
def create_section(conn, actor, section_id, threshold):
    require_staff(actor)
    if not re.fullmatch(r"[A-Za-z0-9 _.\-]{1,40}", section_id or ""):
        raise UploadError("Class names may use letters, numbers, spaces, - _ . (max 40 characters).")
    policy.set_config(conn, actor, section_id, threshold, matcher.MODEL_VERSION)


def _students(conn, section_id):
    return {r["student_id"]: r["name"] for r in conn.execute(
        "SELECT student_id, name FROM students WHERE section_id=?", (section_id,))}


def _fuzzy(name, known):
    """known: {student_id: display name}. Returns student_id or None."""
    n = identity.clean_name(name)
    if len(n) < 4:
        return None
    by_clean = {identity.clean_name(v): k for k, v in known.items()}
    hit = difflib.get_close_matches(n, list(by_clean), n=1, cutoff=0.82)
    return by_clean[hit[0]] if hit else None


def _add_student(conn, section_id, sid, name, known):
    pos = conn.execute("SELECT COALESCE(MAX(roster_pos),-1)+1 FROM students WHERE section_id=?", (section_id,)).fetchone()[0]
    conn.execute("INSERT INTO students VALUES(?,?,?,?)", (sid, _display_name(name) or sid, section_id, pos))
    known[sid] = _display_name(name) or sid


def enroll_from_sheet(conn, actor, section_id, path, progress=None):
    """Use a (first-week) sheet to build the roster and each student's reference signature."""
    require_staff(actor)
    policy.get_config(conn, section_id)                       # class must exist
    rows, skipped = _read_pages(load_pages(path), progress, "Setting up")
    known = _students(conn, section_id)
    enrolled = added = no_signature = unreadable = 0
    seen = set()
    for r in rows:
        z, n = identity.normalize_z(r["znum"]), identity.clean_name(r["name"])
        if z:
            sid = conn.execute("SELECT student_id FROM student_alias WHERE alias=?", (z,)).fetchone()
            sid = sid["student_id"] if sid else (z if z in known else _fuzzy(r["name"], known))
        else:
            sid = _fuzzy(r["name"], known)
        if sid is None:
            if not z and len(n) < 4:
                if _has_ink(r["sig"]):
                    unreadable += 1                            # a signature we could not tie to a name
                continue
            sid = z or "N:" + n
            with conn:
                _add_student(conn, section_id, sid, r["name"], known)
            added += 1
        if sid in seen:
            continue
        if not _has_ink(r["sig"]):
            no_signature += 1                                  # on the roster but did not sign
            continue
        v = reference_store.enroll(conn, actor, sid, r["sig"])
        with conn:
            conn.execute("INSERT OR REPLACE INTO display_images VALUES('ref',?,?,?)", (sid, v, _png(r["sig_wide"])))
        seen.add(sid); enrolled += 1
    with conn:
        audit.log(conn, "ROSTER_SETUP", actor.user_id,
                  {"section_id": section_id, "references": enrolled, "new_students": added,
                   "pages_without_table": skipped})
    return {"section_id": section_id, "references": enrolled, "new_students": added,
            "students": len(known), "no_signature": no_signature, "unreadable": unreadable,
            "pages_skipped": skipped}


# ---- sessions ------------------------------------------------------------------------------
def process_sheet(conn, actor, section_id, session_date, path, progress=None):
    """Read an attendance sheet and route every row through the policy engine."""
    require_staff(actor)
    threshold, _ = policy.get_config(conn, section_id)
    try:
        pages = load_pages(path)
    except UploadError as e:
        with conn:
            audit.log(conn, "UPLOAD_FAILED", actor.user_id, {"file": str(path), "error": str(e)})
        raise
    scaled = (lambda f, m: progress(0.6 * f, m)) if progress else None
    rows, skipped = _read_pages(pages, scaled, "Reading sheet")
    if not rows:
        with conn:
            audit.log(conn, "UPLOAD_FAILED", actor.user_id, {"file": str(path), "error": "no table found"})
        raise UploadError("No attendance table was found in that file. Check that it is a photo or scan of the "
                          "ruled sign-in sheet.")
    scan_id = uuid.uuid4().hex[:12]
    with conn:
        conn.execute("INSERT INTO scans VALUES(?,?,?,?,?,?)",
                     (scan_id, section_id, session_date, str(path), actor.user_id, now_iso()))
        audit.log(conn, "SCAN_UPLOADED", actor.user_id,
                  {"section_id": section_id, "session_date": session_date, "pages": len(pages),
                   "pages_without_table": skipped}, scan_id=scan_id)
    known = _students(conn, section_id)
    counts = {AUTO_PRESENT: 0, NEEDS_REVIEW: 0, NO_REFERENCE_ON_FILE: 0, UNRESOLVED_ROW: 0,
              "SKIPPED_EXISTING_RECORD": 0, "ignored_blank_rows": 0}
    for i, r in enumerate(rows):
        if progress and i % 5 == 0:
            progress(0.6 + 0.4 * i / len(rows), f"Matching signatures: row {i + 1} of {len(rows)}")
        z, ink = identity.normalize_z(r["znum"]), _has_ink(r["sig"])
        sid = None
        if z:
            a = conn.execute("SELECT student_id FROM student_alias WHERE alias=?", (z,)).fetchone()
            sid = a["student_id"] if a else (z if z in known else None)
            if sid is None:
                sid = _fuzzy(r["name"], known)
                if sid:                                        # same person, now seen with a Z-Number
                    with conn:
                        conn.execute("INSERT OR IGNORE INTO student_alias VALUES(?,?)", (z, sid))
                else:                                          # printed Z-Number is reliable: new student
                    with conn:
                        _add_student(conn, section_id, z, r["name"], known)
                    sid = z
        else:
            sid = _fuzzy(r["name"], known)
        if sid is None and not ink:
            counts["ignored_blank_rows"] += 1                  # ruled-line artefact / empty row: nothing to review
            continue
        with conn:
            conn.execute("INSERT INTO row_records VALUES(?,?,?,?,?)", (scan_id, i, sid, _png(r["sig"]), None))
            conn.execute("INSERT OR REPLACE INTO display_images VALUES('row',?,?,?)", (scan_id, i, _png(r["sig_wide"])))
        common = dict(scan_id=scan_id, row_index=i, student_id=sid, section_id=section_id, session_date=session_date)
        score, ref_v = None, None
        if sid is None:
            outcome = UNRESOLVED_ROW
            policy.route_to_review(conn, reason=UNRESOLVED_ROW, **common)
        else:
            ref, ref_v = reference_store.get_reference(conn, sid)
            if ref is None:
                outcome = NO_REFERENCE_ON_FILE
                policy.route_to_review(conn, reason=NO_REFERENCE_ON_FILE, **common)
            else:
                score = matcher.score(r["sig"], ref)
                with conn:
                    conn.execute("INSERT INTO match_records VALUES(?,?,?,?,?,?,?)",
                                 (scan_id, i, sid, score, matcher.MODEL_VERSION, ref_v, now_iso()))
                outcome = policy.apply(conn, score=score, reference_version=ref_v, **common)
        counts[outcome] = counts.get(outcome, 0) + 1
        with conn:
            conn.execute("INSERT INTO row_info VALUES(?,?,?,?,?,?,?)",
                         (scan_id, i, r["name"], r["znum"], r["page"], outcome, score))
    return {"scan_id": scan_id, "section_id": section_id, "session_date": session_date,
            "counts": counts, "pages_skipped": skipped, "rows": len(rows)}
