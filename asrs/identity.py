"""Row identity for photographed sheets: which student does this row belong to?

OCR output is noisy, so identity is resolved in this order:
  1. Z-Number (printed, digits only, far more reliable than names), then
  2. fuzzy match of the printed name against names already tied to a Z-Number.
Rows that resolve to neither are returned as None and go to review as UNRESOLVED_ROW;
they are never guessed at (report Section 7.4).

Student keys are the Z-Number ("Z12345678"), or "N:<name>" for a student only ever seen by name.
"""
import difflib
import re
from collections import Counter, defaultdict


def normalize_z(text):
    """OCR often reads the leading Z as a 2 (-> 9 digits). Returns 'Z########' or None."""
    digits = re.sub(r"\D", "", text or "")
    if len(digits) == 9:
        digits = digits[1:]
    return "Z" + digits if len(digits) == 8 else None


def clean_name(text):
    t = re.sub(r"\(.*?\)", " ", text or "")                  # "(She/Her)" etc.
    t = re.sub(r"[^A-Za-z' \-]", " ", t)
    return " ".join(t.lower().split())


class Roster:
    def __init__(self, rows, cutoff=0.82):
        """rows: dicts with 'name' and 'z' (raw OCR strings). Learns Z -> name from rows that have both."""
        self.cutoff = cutoff
        names = defaultdict(Counter)
        for r in rows:
            z, n = normalize_z(r.get("z")), clean_name(r.get("name"))
            if z and len(n) >= 4:
                names[z][n] += 1
        self.canon = {z: c.most_common(1)[0][0] for z, c in names.items()}
        self._by_name = {n: z for z, n in self.canon.items()}

    def resolve(self, row):
        z = normalize_z(row.get("z"))
        if z:
            return z
        n = clean_name(row.get("name"))
        if len(n) < 4:
            return None
        hit = difflib.get_close_matches(n, list(self._by_name), n=1, cutoff=self.cutoff)
        return self._by_name[hit[0]] if hit else "N:" + n
