"""Score-separability evaluation (FR-4 / NFR-8 baseline). Run: python evaluate.py"""
import json, sys
import numpy as np
from asrs import synthetic as syn, matcher

def run(n_students=40, genuine_per=5, seed=1):
    rng = np.random.default_rng(seed)
    genuine, impostor = [], []
    for s in range(n_students):
        ref = syn.signature(s, 10_000 + s)
        for k in range(genuine_per):
            genuine.append(matcher.score(syn.signature(s, 20_000 + s * 10 + k), ref))
        for _ in range(genuine_per):
            o = int(rng.integers(0, n_students))
            if o == s:
                o = (o + 1) % n_students
            impostor.append(matcher.score(syn.signature(o, 30_000 + int(rng.integers(1e6))), ref))
    g, i = np.array(genuine), np.array(impostor)
    # Threshold = lowest value with false-accept rate <= 1% on this data.
    cands = np.linspace(0, 1, 501)
    thr = next(t for t in cands if (i >= t).mean() <= 0.01)
    return {
        "model_version": matcher.MODEL_VERSION,
        "genuine": {"n": len(g), "mean": round(g.mean(), 3), "min": round(g.min(), 3)},
        "impostor": {"n": len(i), "mean": round(i.mean(), 3), "max": round(i.max(), 3)},
        "suggested_threshold_FAR<=1%": round(float(thr), 3),
        "false_accept_rate": round(float((i >= thr).mean()), 4),
        "false_reject_rate": round(float((g < thr).mean()), 4),
        "note": "Synthetic data only; re-run on real consented samples before deployment.",
    }

if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
