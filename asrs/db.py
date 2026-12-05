import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(user_id TEXT PRIMARY KEY, name TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('instructor','ta','student')));
CREATE TABLE IF NOT EXISTS students(student_id TEXT PRIMARY KEY, name TEXT NOT NULL,
    section_id TEXT NOT NULL, roster_pos INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS reference_signatures(student_id TEXT NOT NULL, version INTEGER NOT NULL,
    image BLOB NOT NULL, enrolled_by TEXT NOT NULL, enrolled_at TEXT NOT NULL,
    PRIMARY KEY(student_id, version));
CREATE TABLE IF NOT EXISTS section_config(section_id TEXT PRIMARY KEY,
    threshold REAL NOT NULL CHECK(threshold BETWEEN 0 AND 1), model_version TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS scans(scan_id TEXT PRIMARY KEY, section_id TEXT NOT NULL,
    session_date TEXT NOT NULL, file_ref TEXT NOT NULL, uploaded_by TEXT NOT NULL, uploaded_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS row_records(scan_id TEXT NOT NULL, row_index INTEGER NOT NULL,
    student_id TEXT, crop BLOB, ocr_confidence REAL, PRIMARY KEY(scan_id, row_index));
CREATE TABLE IF NOT EXISTS match_records(scan_id TEXT NOT NULL, row_index INTEGER NOT NULL,
    student_id TEXT NOT NULL, confidence REAL NOT NULL, model_version TEXT NOT NULL,
    reference_version INTEGER, matched_at TEXT NOT NULL, PRIMARY KEY(scan_id, row_index));
CREATE TABLE IF NOT EXISTS review_items(item_id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id TEXT NOT NULL, row_index INTEGER NOT NULL, student_id TEXT, section_id TEXT NOT NULL,
    session_date TEXT NOT NULL, reason TEXT NOT NULL, confidence REAL, reference_version INTEGER,
    status TEXT NOT NULL DEFAULT 'PENDING', created_at TEXT NOT NULL, resolved_at TEXT);
CREATE TABLE IF NOT EXISTS attendance(student_id TEXT NOT NULL, section_id TEXT NOT NULL,
    session_date TEXT NOT NULL, status TEXT NOT NULL, decision_source TEXT NOT NULL,
    confidence REAL, reviewer_id TEXT, timestamp TEXT NOT NULL,
    PRIMARY KEY(student_id, section_id, session_date));
CREATE TABLE IF NOT EXISTS audit_log(entry_id INTEGER PRIMARY KEY AUTOINCREMENT, scan_id TEXT,
    row_index INTEGER, student_id TEXT, event_type TEXT NOT NULL, payload TEXT NOT NULL,
    actor TEXT NOT NULL, timestamp TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS row_info(scan_id TEXT NOT NULL, row_index INTEGER NOT NULL, ocr_name TEXT,
    ocr_z TEXT, page INTEGER, outcome TEXT, confidence REAL, PRIMARY KEY(scan_id, row_index));
CREATE TABLE IF NOT EXISTS display_images(kind TEXT NOT NULL, key1 TEXT NOT NULL, key2 INTEGER NOT NULL,
    png BLOB NOT NULL, PRIMARY KEY(kind, key1, key2));   -- padded crops shown to people; scoring uses the tight crops
CREATE TABLE IF NOT EXISTS student_alias(alias TEXT PRIMARY KEY, student_id TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log
    BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log
    BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
"""


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path=":memory:"):
    conn = sqlite3.connect(str(path), timeout=30)      # web UI: a background job writes while pages read
    conn.row_factory = sqlite3.Row
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn
