"""Context + Rules Integration, part 1: Scan Intake + row segmentation (FR-1, FR-2).

Segmentation finds the sheet's ruled lines (not a fixed grid), treats the first
band as the header, and takes the right-most column as the signature column.
Student identity comes from ROSTER ORDER (the OCR step is a stub, Section 8.1 step 2).
Not handled yet: skewed scans, multi-page sheets, OCR of printed names.
"""
import cv2
import numpy as np
from pdf2image import convert_from_path


class IntakeError(ValueError):
    pass


def load_scan(path):
    path = str(path)
    with open(path, "rb") as f:
        head = f.read(8)
    if head.startswith(b"%PDF"):
        pages = convert_from_path(path, dpi=200)
        if not pages:
            raise IntakeError("PDF contains no pages")
        return cv2.cvtColor(np.array(pages[0].convert("RGB")), cv2.COLOR_RGB2GRAY)
    if head.startswith(b"\xff\xd8\xff"):
        img = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
        if img is None:
            raise IntakeError("unreadable JPEG")
        return img
    raise IntakeError("unsupported file type: upload a PDF or JPEG scan")


def _groups(mask_1d):
    idx, out, start = np.flatnonzero(mask_1d), [], None
    for k, i in enumerate(idx):
        if start is None:
            start = prev = i
        elif i != prev + 1:
            out.append((start + prev) // 2); start = i
        prev = i
    if start is not None:
        out.append((start + prev) // 2)
    return out


def segment(gray):
    """Return (list of (y0,y1) data rows, (x0,x1) signature column)."""
    h, w = gray.shape
    _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    hor = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (w // 4, 1)))
    ver = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 40)))
    hp, vp = hor.sum(axis=1).astype(float), ver.sum(axis=0).astype(float)
    if hp.max() == 0 or vp.max() == 0:
        raise IntakeError("could not find a ruled attendance table in this scan")
    ys, xs = _groups(hp > 0.6 * hp.max()), _groups(vp > 0.6 * vp.max())
    if len(ys) < 3 or len(xs) < 2:
        raise IntakeError("attendance table not recognised")
    rows = list(zip(ys[1:-1], ys[2:]))             # drop header band (ys[0]..ys[1])
    return rows, (xs[-2], xs[-1])


def crops(gray, rows, col, margin=8):
    x0, x1 = col
    return [gray[y0 + margin:y1 - margin, x0 + margin:x1 - margin] for y0, y1 in rows]
