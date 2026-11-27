"""Synthetic signature + attendance-sheet generator (test fixtures, NFR-9).

Real student signatures are education records (FERPA), so the prototype is
developed and evaluated on generated signatures. Each "student" is a seed that
defines a stroke template; each "sample" re-renders that template with
hand-like variation (jitter, rotation, scale, pen width, scan noise).
"""
import cv2
import numpy as np
from scipy.interpolate import CubicSpline

SIG_W, SIG_H = 600, 200


def make_template(seed: int):
    rng = np.random.default_rng(seed)
    n_strokes = int(rng.integers(2, 5))
    strokes = []
    for s in range(n_strokes):
        k = int(rng.integers(5, 9))
        x0 = s / n_strokes * 0.8
        xs = np.sort(rng.uniform(x0, x0 + 0.35, k))
        ys = rng.uniform(0.1, 0.9, k)
        strokes.append(np.column_stack([xs, ys]))
    return strokes


def render(template, rng, jitter=0.012):
    img = np.full((SIG_H, SIG_W), 255, np.uint8)
    ang = np.deg2rad(rng.uniform(-3, 3))
    sx, sy = rng.uniform(0.93, 1.07, 2)
    rot = np.array([[np.cos(ang), -np.sin(ang)], [np.sin(ang), np.cos(ang)]])
    thick = int(rng.integers(3, 6))
    for pts in template:
        p = pts + rng.normal(0, jitter, pts.shape)
        p = (p - 0.5) * [sx, sy] @ rot.T + 0.5
        t = np.linspace(0, 1, len(p))
        cs = CubicSpline(t, p, bc_type="natural")
        q = cs(np.linspace(0, 1, 200))
        q = np.column_stack([q[:, 0] * (SIG_W - 40) + 20, q[:, 1] * (SIG_H - 40) + 20])
        cv2.polylines(img, [q.astype(np.int32)], False, 0, thick, cv2.LINE_AA)
    img = cv2.GaussianBlur(img, (3, 3), 0)
    noise = rng.normal(0, 4, img.shape)
    return np.clip(img + noise, 0, 255).astype(np.uint8)


def signature(student_seed: int, sample_seed: int, jitter=0.012):
    """One handwritten-looking sample of student `student_seed`'s signature."""
    return render(make_template(student_seed), np.random.default_rng(sample_seed), jitter)


# ---- attendance sheet ------------------------------------------------------
PAGE_W, PAGE_H = 1700, 2200
COL_X = [100, 200, 800, 1600]          # left, after "#", after name, right
TABLE_Y0, ROW_H_MAX = 250, 120


def make_sheet(roster_names, signatures, path, seed=0):
    """Draw a ruled sign-in sheet. `signatures[i]` is a gray image or None (blank)."""
    n = len(roster_names)
    row_h = min(ROW_H_MAX, (PAGE_H - 100 - TABLE_Y0) // (n + 1))
    page = np.full((PAGE_H, PAGE_W), 255, np.uint8)
    cv2.putText(page, "CEN 4010 - Attendance Sheet", (100, 140),
                cv2.FONT_HERSHEY_SIMPLEX, 2, 0, 3, cv2.LINE_AA)
    ys = [TABLE_Y0 + i * row_h for i in range(n + 2)]       # header + n rows
    for y in ys:
        cv2.line(page, (COL_X[0], y), (COL_X[-1], y), 0, 3)
    for x in COL_X:
        cv2.line(page, (x, ys[0]), (x, ys[-1]), 0, 3)
    for j, h in enumerate(["#", "Printed name", "Signature"]):
        cv2.putText(page, h, (COL_X[j] + 15, ys[0] + row_h - 35),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.2, 0, 2, cv2.LINE_AA)
    for i, name in enumerate(roster_names):
        top = ys[i + 1]
        cv2.putText(page, str(i + 1), (COL_X[0] + 25, top + row_h - 40),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.1, 0, 2, cv2.LINE_AA)
        cv2.putText(page, name, (COL_X[1] + 15, top + row_h - 40),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.1, 0, 2, cv2.LINE_AA)
        sig = signatures[i]
        if sig is not None:
            cw, ch = COL_X[3] - COL_X[2] - 30, row_h - 24
            f = min(cw / sig.shape[1], ch / sig.shape[0])
            small = cv2.resize(sig, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
            x = COL_X[2] + 15 + (cw - small.shape[1]) // 2
            y = top + 12 + (ch - small.shape[0]) // 2
            roi = page[y:y + small.shape[0], x:x + small.shape[1]]
            page[y:y + small.shape[0], x:x + small.shape[1]] = np.minimum(roi, small)
    rng = np.random.default_rng(seed)
    page = np.clip(page + rng.normal(0, 3, page.shape), 0, 255).astype(np.uint8)
    cv2.imwrite(str(path), page, [cv2.IMWRITE_JPEG_QUALITY, 92])
    return path
