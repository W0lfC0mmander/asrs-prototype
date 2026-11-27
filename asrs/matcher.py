"""GenAI Option Framing Service stand-in: baseline signature similarity (FR-4).

Deliberately a classical baseline (Section 8.1 step 3), not a deep model:
binarise -> crop to ink -> normalise size -> blur (shift tolerance) ->
Pearson correlation, blended with aspect-ratio similarity. It returns a score
in [0,1] and NEVER a status. Swap this module for a stronger model later; the
interface `score(crop, reference) -> float` and MODEL_VERSION stay the same.
"""
import cv2
import numpy as np

MODEL_VERSION = "baseline-blurcorr-0.1"
CANVAS = (256, 96)            # w, h
BLUR_SIGMA = 4.0


def _ink_mask(gray):
    _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(bw, connectivity=8)
    keep = np.zeros_like(bw)
    for i in range(1, n):                       # drop specks of scan noise
        if stats[i, cv2.CC_STAT_AREA] >= 12:
            keep[lab == i] = 255
    return keep


def _normalise(gray):
    """Return (float image on fixed canvas, aspect ratio) or (None, None) if blank."""
    mask = _ink_mask(gray)
    ys, xs = np.nonzero(mask)
    if len(xs) < 40:
        return None, None
    crop = mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    h, w = crop.shape
    cw, ch = CANVAS
    f = min((cw - 16) / w, (ch - 16) / h)
    crop = cv2.resize(crop, (max(1, int(w * f)), max(1, int(h * f))), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((ch, cw), np.uint8)
    y, x = (ch - crop.shape[0]) // 2, (cw - crop.shape[1]) // 2
    canvas[y:y + crop.shape[0], x:x + crop.shape[1]] = crop
    return cv2.GaussianBlur(canvas.astype(np.float32) / 255.0, (0, 0), BLUR_SIGMA), w / h


def score(crop_gray, reference_gray) -> float:
    a, ar_a = _normalise(crop_gray)
    b, ar_b = _normalise(reference_gray)
    if a is None or b is None:                  # blank cell / blank reference
        return 0.0
    corr = float(np.corrcoef(a.ravel(), b.ravel())[0, 1])
    aspect = min(ar_a, ar_b) / max(ar_a, ar_b)
    return float(np.clip(0.8 * max(corr, 0.0) + 0.2 * aspect, 0.0, 1.0))
