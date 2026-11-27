"""Audit Log Service (NFR-3). Append-only (enforced by DB triggers).
Callers wrap in `with conn:` so the log row commits atomically with the change."""
import json
from .db import now_iso


def log(conn, event_type, actor, payload, scan_id=None, row_index=None, student_id=None):
    conn.execute(
        "INSERT INTO audit_log(scan_id,row_index,student_id,event_type,payload,actor,timestamp)"
        " VALUES(?,?,?,?,?,?,?)",
        (scan_id, row_index, student_id, event_type, json.dumps(payload, sort_keys=True), actor, now_iso()))


def query_log(conn, scan_id=None, student_id=None, since=None, until=None):
    sql, args = "SELECT * FROM audit_log WHERE 1=1", []
    for col, val, op in [("scan_id", scan_id, "="), ("student_id", student_id, "="),
                         ("timestamp", since, ">="), ("timestamp", until, "<=")]:
        if val is not None:
            sql += f" AND {col} {op} ?"; args.append(val)
    return [dict(r) for r in conn.execute(sql + " ORDER BY entry_id", args)]
