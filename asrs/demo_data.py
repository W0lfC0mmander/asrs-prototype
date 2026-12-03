"""Builds a small synthetic course section used by the demo and the tests."""
from . import auth, policy, reference_store
from .auth import Actor
from . import synthetic as syn
from .db import connect

NAMES = ["Ana Reyes", "Ben Okafor", "Chloe Tran", "Dev Patel", "Eli Novak",
         "Fatima Aziz", "Gus Lindqvist", "Hana Kim", "Ivan Petrov"]
SECTION = "CEN4010-01"
THRESHOLD = 0.55          # from evaluate.py (FAR <= 1% on synthetic data)


def build(db_path=":memory:", enroll_last=False):
    conn = connect(db_path)
    with conn:
        conn.executemany("INSERT INTO users VALUES(?,?,?)", [
            ("kosh", "Prof. Kosh", "instructor"), ("ta1", "TA One", "ta"), ("stu1", "A Student", "student")])
        for i, n in enumerate(NAMES):
            conn.execute("INSERT INTO students VALUES(?,?,?,?)", (f"S{i:03d}", n, SECTION, i))
    kosh = auth.get_actor(conn, "kosh")
    policy.set_config(conn, kosh, SECTION, THRESHOLD, "baseline-blurcorr-0.3")
    n_enrol = len(NAMES) if enroll_last else len(NAMES) - 1     # last student: no reference on file
    for i in range(n_enrol):
        reference_store.enroll(conn, kosh, f"S{i:03d}", syn.signature(i, 10_000 + i))
    return conn
