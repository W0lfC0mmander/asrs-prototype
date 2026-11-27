"""Minimal role lookup. PROTOTYPE ONLY: no passwords/sessions (see README limitations)."""
from collections import namedtuple
from .constants import STAFF_ROLES

Actor = namedtuple("Actor", "user_id role")


def get_actor(conn, user_id):
    row = conn.execute("SELECT user_id, role FROM users WHERE user_id=?", (user_id,)).fetchone()
    if row is None:
        raise PermissionError(f"unknown user {user_id!r}")
    return Actor(row["user_id"], row["role"])


def require_staff(actor):
    if actor is None or actor.role not in STAFF_ROLES:
        raise PermissionError("instructional-staff role required")
