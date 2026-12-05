"""Intake for REAL photographed/scanned sign-in sheets (extends intake.py).

Handles what the synthetic sheets did not have: tilted photos, shadows, tables of
2 columns (name | signature) or 3 (name | Z-number | signature), continuation pages
with no header, and free-form overflow pages (returned as ok=False, never guessed at).

Row separators are only trusted if they span the printed-name column. That rejects the
long strike-through lines students draw for absent classmates, which only cross the
signature column.
"""
import re

import cv2
import numpy as np
import pytesseract


def _binarise(gray):
    blur = cv2.GaussianBlur(gray, (3, 3), 0)
    return cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                 cv2.THRESH_BINARY_INV, 51, 12)


def deskew(gray):
    """Rotate so the table's ruled lines are horizontal. Returns (gray, angle_deg)."""
    bw = _binarise(gray)
    lines = cv2.HoughLinesP(bw, 1, np.pi / 1440, threshold=150,
                            minLineLength=gray.shape[1] // 5, maxLineGap=25)
    angs, wts = [], []
    for l in (lines.reshape(-1, 4) if lines is not None else []):
        x1, y1, x2, y2 = l
        a = np.degrees(np.arctan2(y2 - y1, x2 - x1))
        if abs(a) < 8:
            angs.append(a); wts.append(np.hypot(x2 - x1, y2 - y1))
    if not angs:
        return gray, 0.0
    order = np.argsort(angs)
    cw = np.cumsum(np.array(wts)[order])
    ang = float(np.array(angs)[order][np.searchsorted(cw, cw[-1] / 2)])
    h, w = gray.shape
    M = cv2.getRotationMatrix2D((w / 2, h / 2), ang, 1.0)
    return cv2.warpAffine(gray, M, (w, h), flags=cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_CONSTANT, borderValue=255), ang


def _fit_vertical(ys, xs):
    a, b = np.polyfit(ys, xs, 1)             # x = a*y + b
    return a, b


def _fit_horizontal(xs, ys):
    m, c = np.polyfit(xs, ys, 1)             # y = m*x + c
    return m, c


def _intersect(vline, hline):
    a, b = vline; m, c = hline
    x = (a * c + b) / (1 - a * m)
    return (x, m * x + c)


def _components(mask, min_len, vertical):
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    out = []
    for i in range(1, n):
        x, y, w, h, _a = stats[i]
        if (h if vertical else w) < min_len:
            continue
        py, px = np.nonzero(lab == i)
        out.append((px, py))
    return out


def find_table(gray):
    """Fit every ruled line separately (photos are keystoned, so lines are not axis-aligned).
    Returns (vlines, hlines) as fitted (a,b)/(m,c) pairs, or None if the page has no table."""
    h, w = gray.shape
    bw = _binarise(gray)
    ver = cv2.morphologyEx(cv2.dilate(bw, np.ones((1, 9), np.uint8)), cv2.MORPH_OPEN,
                           cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(60, h // 20))))
    vcomps = _components(ver, min_len=0.15 * h, vertical=True)
    vcomps = [(px, py) for px, py in vcomps if 0.03 * w < px.mean() < 0.97 * w]
    if len(vcomps) < 3:
        return None
    tallest = max(py.max() - py.min() for px, py in vcomps)
    vlines = [(_fit_vertical(py, px), px.mean()) for px, py in vcomps
              if py.max() - py.min() >= 0.35 * tallest]
    vlines.sort(key=lambda t: t[1])
    merged = []
    for fit, xm in vlines:                                    # merge double lines
        if not merged or xm - merged[-1][1] > 0.03 * w:
            merged.append((fit, xm))
    if len(merged) < 3:
        return None
    vfits = [f for f, _ in merged]
    yy = h / 2
    xl, xr = vfits[0][0] * yy + vfits[0][1], vfits[-1][0] * yy + vfits[-1][1]
    name_r = vfits[1][0] * yy + vfits[1][1]
    table_w = xr - xl
    hor = cv2.morphologyEx(cv2.dilate(bw, np.ones((9, 1), np.uint8)), cv2.MORPH_OPEN,
                           cv2.getStructuringElement(cv2.MORPH_RECT, (max(30, int(table_w // 12)), 1)))
    hcomps = _components(hor, min_len=0.5 * table_w, vertical=False)
    lines = []
    for px, py in hcomps:
        # a row separator must start at the table's left edge; strike-throughs start inside the sig column
        if px.min() > xl + 0.25 * (name_r - xl) or px.max() < name_r:
            continue
        m, c = _fit_horizontal(px, py)
        lines.append(((m, c), m * (xl + name_r) / 2 + c))
    lines.sort(key=lambda t: t[1])
    hl = []
    for fit, ym in lines:
        if not hl or ym - hl[-1][1] > 20:
            hl.append((fit, ym))
    if len(hl) < 4:
        return None
    return vfits, [f for f, _ in hl]


def _cell(gray, v0, v1, h0, h1, margin=6, vpad=0):
    """Perspective-rectify the cell bounded by vertical lines v0,v1 and horizontal lines h0,h1.
    vpad > 0 grows the cell up and down by that many pixels (handwriting often spills over the rules)."""
    if vpad:
        h0, h1 = (h0[0], h0[1] - vpad), (h1[0], h1[1] + vpad)
    tl, tr = _intersect(v0, h0), _intersect(v1, h0)
    bl, br = _intersect(v0, h1), _intersect(v1, h1)
    cw = int(max(np.hypot(*np.subtract(tr, tl)), np.hypot(*np.subtract(br, bl))))
    ch = int(max(np.hypot(*np.subtract(bl, tl)), np.hypot(*np.subtract(br, tr))))
    if cw < 20 or ch < 12:
        return np.full((12, 20), 255, np.uint8)
    src = np.float32([tl, tr, br, bl]); dst = np.float32([[0, 0], [cw, 0], [cw, ch], [0, ch]])
    cell = cv2.warpPerspective(gray, cv2.getPerspectiveTransform(src, dst), (cw, ch),
                               borderMode=cv2.BORDER_REPLICATE)
    m = min(margin, ch // 4, cw // 4)
    return cell[m:ch - m, m:cw - m]


def _ocr(img, config, scale=2):
    if img.size == 0:
        return ""
    img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    img = cv2.copyMakeBorder(img, 8, 8, 8, 8, cv2.BORDER_CONSTANT, value=255)
    _, th = cv2.threshold(img, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return pytesseract.image_to_string(th, config=config).strip()


_ZRE = re.compile(r"\d{7,}")


def _shift(line, dx):
    return (line[0], line[1] + dx)


def _layout(gray, vl, hl):
    """Decide which interval is name / Z-number / signature by reading the cells,
    not by counting ruled lines (borders can be faint or cut off by the photo edge)."""
    h, w = gray.shape
    ivs = [(vl[k], vl[k + 1]) for k in range(len(vl) - 1)]
    mid = (len(hl) - 1) // 2
    sample = [(hl[k], hl[k + 1]) for k in range(max(0, mid - 3), min(len(hl) - 1, mid + 3))]
    zi = None
    for k, (v0, v1) in enumerate(ivs):
        hits = sum(bool(_ZRE.search(_ocr(_cell(gray, v0, v1, h0, h1), "--psm 7 -c tessedit_char_whitelist=Z0123456789")))
                   for h0, h1 in sample)
        if sample and hits >= 0.5 * len(sample):
            zi = k; break
    yy = h / 2
    width = lambda iv: (iv[1][0] * yy + iv[1][1]) - (iv[0][0] * yy + iv[0][1])
    if zi is not None:
        name_iv = ivs[zi - 1] if zi >= 1 else ((0.0, 0.0), vl[0])          # left border cut off by photo
        z_iv = ivs[zi]
        ext = 0.9 * (width(name_iv) if zi >= 1 else width(z_iv) * 2)
        sig_iv = ivs[zi + 1] if zi + 1 < len(ivs) else (vl[zi + 1], _shift(vl[zi + 1], ext))
    else:
        name_iv, z_iv = ivs[0], None
        sig_iv = ivs[1] if len(ivs) > 1 else (vl[1], _shift(vl[1], 0.9 * width(ivs[0])))
    return name_iv, z_iv, sig_iv


def analyse_page(gray, do_ocr=True):
    """-> dict(ok, angle, rows=[{name,znum,sig,name_img}]). ok=False for non-table pages."""
    gray, angle = deskew(gray)
    t = find_table(gray)
    if t is None:
        return {"ok": False, "angle": angle, "rows": []}
    vl, hl = t
    name_iv, z_iv, sig_iv = _layout(gray, vl, hl)
    rows = []
    pairs = list(zip(hl[:-1], hl[1:]))
    pitches = [abs(b[1] - a[1]) for a, b in pairs]
    typical = float(np.median(pitches))
    for (h0, h1), pitch in zip(pairs, pitches):
        if pitch < 0.55 * typical:                     # a sliver between two rules is not a table row
            continue
        row = {"name_img": _cell(gray, *name_iv, h0, h1), "sig": _cell(gray, *sig_iv, h0, h1),
               "sig_loose": _cell(gray, *sig_iv, h0, h1, margin=2),
               "sig_wide": _cell(gray, *sig_iv, h0, h1, margin=2, vpad=int(0.22 * pitch))}
        if do_ocr:
            row["name"] = " ".join(_ocr(row["name_img"], "--psm 7").split())
            row["znum"] = (_ocr(_cell(gray, *z_iv, h0, h1), "--psm 7 -c tessedit_char_whitelist=Z0123456789")
                           if z_iv else "")
        rows.append(row)
    if do_ocr:                                       # header band, if present, has the word "name"
        rows = [r for r in rows if "name" not in r["name"].lower()]
    return {"ok": len(rows) >= 3, "angle": angle, "n_vlines": len(vl), "n_hlines": len(hl),
            "has_z": z_iv is not None, "rows": rows, "gray": gray, "vl": vl, "hl": hl}
