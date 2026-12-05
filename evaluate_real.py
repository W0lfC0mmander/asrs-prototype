"""Evaluate the matcher and policy on REAL photographed sign-in sheets.

    python evaluate_real.py --reference first_week.pdf --tests week2.pdf week3.pdf ... [--cache DIR]

The first-week sheet supplies each student's reference signature (report FR-9: enrolment from an
authorised initial submission). Later sheets are the test signatures. Real sheets are student
education records: pass them as arguments, keep them out of the repository, and read only the
aggregate numbers this script prints (it prints no names or Z-Numbers).

Caveat: there is no hand-labelled ground truth. A later signature is ASSUMED to be genuine for the
student whose row it is on. Proxy signing, if any, appears as a false reject.
"""
import argparse, os, pickle, re, sys
import cv2
import numpy as np
from pdf2image import convert_from_path
from asrs import identity, matcher, photoscan


def load_rows(pdf, cache=None):
    key = os.path.join(cache, os.path.basename(pdf) + ".pkl") if cache else None
    if key and os.path.exists(key):
        return pickle.load(open(key, "rb"))
    date = re.search(r"\d{4}-\d{2}-\d{2}", pdf)
    date = date.group(0) if date else os.path.basename(pdf)
    rows, skipped = [], 0
    for pno, page in enumerate(convert_from_path(pdf, dpi=72)):       # pages embed scans at 72 ppi = native size
        r = photoscan.analyse_page(cv2.cvtColor(np.array(page.convert("RGB")), cv2.COLOR_RGB2GRAY))
        if not r["ok"]:
            skipped += 1
            continue
        for i, row in enumerate(r["rows"]):
            rows.append({"date": date, "page": pno, "row": i, "name": row["name"], "z": row["znum"], "sig": row["sig"],
                         "sig_loose": row["sig_loose"], "sig_wide": row["sig_wide"]})
    out = {"rows": rows, "pages_skipped": skipped}
    if key:
        os.makedirs(cache, exist_ok=True)
        pickle.dump(out, open(key, "wb"))
    return out


def features(rows):
    feats = [matcher._normalise(r["sig"]) for r in rows]
    return feats


def score_matrix(tests, refs):
    """Vectorised version of matcher.score (verified equal below)."""
    def stack(fs):
        ok = np.array([f[0] is not None for f in fs])
        mat = np.zeros((len(fs), matcher.CANVAS[0] * matcher.CANVAS[1]), np.float32)
        asp = np.ones(len(fs))
        for i, (img, ar) in enumerate(fs):
            if img is not None:
                v = img.ravel(); mat[i] = (v - v.mean()) / (v.std() + 1e-9); asp[i] = ar
        return mat, asp, ok
    tm, ta, tok = stack(tests); rm, ra, rok = stack(refs)
    corr = tm @ rm.T / tm.shape[1]
    asp = np.minimum.outer(ta, ra) / np.maximum.outer(ta, ra)
    s = np.clip(0.8 * np.maximum(corr, 0) + 0.2 * asp, 0, 1)
    s[~tok, :] = 0; s[:, ~rok] = 0
    return s


def far_frr(gen, imp, t):
    return float((imp >= t).mean()), float((gen < t).mean())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reference", required=True)
    ap.add_argument("--tests", nargs="+", required=True)
    ap.add_argument("--cache")
    ap.add_argument("--target-far", type=float, default=0.01)
    ap.add_argument("--variant", default="sig", choices=["sig", "sig_loose", "sig_wide"],
                    help="which cell crop to score: tight (default), loose margin, or padded past the ruled lines")
    a = ap.parse_args()

    ref_d = load_rows(a.reference, a.cache)
    test_d = [load_rows(p, a.cache) for p in a.tests]
    for d in [ref_d] + test_d:                      # score the chosen crop variant
        for r in d["rows"]:
            r["sig"] = r[a.variant]
    all_rows = ref_d["rows"] + [r for d in test_d for r in d["rows"]]
    roster = identity.Roster(all_rows)
    print(f"pages with no ruled table (skipped, not guessed): {ref_d['pages_skipped'] + sum(d['pages_skipped'] for d in test_d)}")
    print(f"students with a printed Z-Number on later sheets: {len(roster.canon)}")

    for r in all_rows:
        r["sid"] = roster.resolve(r)
    refs, seen = [], set()
    for r in ref_d["rows"]:
        if r["sid"] and r["sid"] not in seen and matcher._normalise(r["sig"])[0] is not None:
            refs.append(r); seen.add(r["sid"])
    print(f"reference signatures enrolled from first-week sheet: {len(refs)}")

    tests = []
    for d in test_d:
        for r in d["rows"]:
            if r["sid"] in seen and matcher._normalise(r["sig"])[0] is not None:
                tests.append(r)
    n_rows = sum(len(d["rows"]) for d in test_d)
    print(f"test rows: {n_rows}; identified+signed+have a reference: {len(tests)}")
    dates = sorted({r["date"] for r in tests})

    S = score_matrix(features(tests), features(refs))
    for k in np.random.default_rng(0).choice(len(tests), 15, replace=False):     # check vectorised == matcher.score
        j = int(np.random.default_rng(k).integers(len(refs)))
        assert abs(S[k, j] - matcher.score(tests[k]["sig"], refs[j]["sig"])) < 2e-3, "score mismatch"

    rid = np.array([r["sid"] for r in refs]); tid = np.array([r["sid"] for r in tests])
    same = tid[:, None] == rid[None, :]
    dts = np.array([r["date"] for r in tests])
    cal = np.isin(dts, dates[: len(dates) // 2]); held = ~cal
    print(f"calibration dates: {dates[: len(dates)//2]} | held-out dates: {dates[len(dates)//2:]}")

    def split(mask):
        sm = S[mask]; sa = same[mask]
        return sm[sa], sm[~sa]

    gc, ic = split(cal); gh, ih = split(held)
    thr = next(t for t in np.linspace(0, 1, 1001) if (ic >= t).mean() <= a.target_far)
    from sklearn.metrics import roc_auc_score
    for name, g, i in [("calibration", gc, ic), ("held-out", gh, ih)]:
        auc = roc_auc_score(np.r_[np.ones(len(g)), np.zeros(len(i))], np.r_[g, i])
        print(f"[{name}] genuine n={len(g)} mean={g.mean():.3f} | impostor n={len(i)} mean={i.mean():.3f} | AUC={auc:.3f}")
    print(f"threshold with FAR<={a.target_far:.0%} on calibration data: {thr:.3f}")
    for label, t in [("current default 0.55", 0.55), (f"calibrated {thr:.3f}", thr)]:
        far, frr = far_frr(gh, ih, t)
        print(f"[held-out @ {label}] false-accept={far:.2%} false-reject (would go to review)={frr:.2%} "
              f"auto-marked={1-frr:.2%} of genuine")
    top1 = [(rid[np.argmax(S[k])] == tid[k]) for k in np.flatnonzero(held)]
    top5 = [(tid[k] in rid[np.argsort(-S[k])[:5]]) for k in np.flatnonzero(held)]
    print(f"[held-out] identification among {len(refs)} students: top-1={np.mean(top1):.1%} top-5={np.mean(top5):.1%} "
          f"(chance top-1 = {1/len(refs):.1%})")


if __name__ == "__main__":
    main()
