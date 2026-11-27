"""Reference Signature Store (FR-3, FR-9, FR-12)."""
import cv2
import numpy as np
from . import audit
from .auth import require_staff
from .db import now_iso


def _png(gray):
    ok, buf = cv2.imencode(".png", gray)
    return buf.tobytes()


def decode(blob):
    return cv2.imdecode(np.frombuffer(blob, np.uint8), cv2.IMREAD_GRAYSCALE)


def enroll(conn, actor, student_id, image_gray):
    """Staff-only. Each call adds a new version; the latest is used for matching."""
    try:
        require_staff(actor)
    except PermissionError:
        with conn:
            audit.log(conn, "ENROLLMENT", getattr(actor, "user_id", "anonymous"),
                      {"outcome": "DENIED"}, student_id=student_id)
        raise
    with conn:
        v = conn.execute("SELECT COALESCE(MAX(version),0)+1 FROM reference_signatures WHERE student_id=?",
                         (student_id,)).fetchone()[0]
        conn.execute("INSERT INTO reference_signatures VALUES(?,?,?,?,?)",
                     (student_id, v, _png(image_gray), actor.user_id, now_iso()))
        audit.log(conn, "ENROLLMENT", actor.user_id, {"outcome": "OK", "version": v}, student_id=student_id)
    return v


def get_reference(conn, student_id, version=None):
    """Return (gray_image, version) for the given/latest version, or (None, None)."""
    if version is None:
        row = conn.execute("SELECT image, version FROM reference_signatures WHERE student_id=?"
                           " ORDER BY version DESC LIMIT 1", (student_id,)).fetchone()
    else:
        row = conn.execute("SELECT image, version FROM reference_signatures WHERE student_id=? AND version=?",
                           (student_id, version)).fetchone()
    return (decode(row["image"]), row["version"]) if row else (None, None)
