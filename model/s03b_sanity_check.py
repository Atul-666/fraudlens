"""Step 3b: sanity check of the anomaly ranking.

The real data has no fraud labels, so this is NOT an accuracy score. Two honest checks instead:

  A) Planted check (test data only): if data/raw/planted_anomalies.json exists, measure how many planted
     fake-reviewer accounts land in the top-K, and where the honest "super-fan" decoys land.
  B) Injection check (works on real data too): copy real reviewers' feature rows, push a few features
     into a known fake pattern (e.g. 30 reviews in one day, 0% verified), score them with the saved model,
     and report what percentile they land in. A useful model should rank them near the top.

Both are reported as sanity checks in the write-up, never as "model accuracy".
"""
import json
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402

PATTERNS = {
    "burst_unverified_5star": {"max_reviews_one_day": 30, "reviews_per_day": 30, "n_reviews": 30,
                               "verified_ratio": 0.0, "pct_five_star": 1.0, "rating_std": 0.0, "avg_rating": 5.0},
    "copy_paste": {"dup_text_ratio": 0.9, "n_reviews": 15, "avg_review_len": 60},
    "high_volume_unverified": {"reviews_per_day": 4.0, "n_reviews": 60, "verified_ratio": 0.0},
}


def planted_check(scores: pd.DataFrame) -> dict | None:
    path = config.DATA_DIR / "raw" / "planted_anomalies.json"
    if not path.exists():
        return None
    planted = json.loads(path.read_text())
    rank = scores.set_index("reviewer_id")["anomaly_rank"]
    out = {}
    fake = [u for k, ids in planted.items() if k != "honest_superfan" for u in ids if u in rank.index]
    for k in (10, 25, 50):
        out[f"planted_fakes_in_top_{k}"] = int((rank.loc[fake] <= k).sum())
    out["planted_fakes_scored"] = len(fake)
    out["median_rank_of_fakes"] = float(rank.loc[fake].median())
    fans = [u for u in planted.get("honest_superfan", []) if u in rank.index]
    if fans:
        out["median_rank_of_honest_superfans"] = float(rank.loc[fans].median())
        out["honest_superfans_model_flagged"] = int(scores.set_index("reviewer_id").loc[fans, "model_flag"].sum())
    out["reviewers_total"] = int(len(scores))
    return out


def injection_check(feats: pd.DataFrame, bundle: dict, n: int = 200, seed: int = 42) -> dict:
    rng = np.random.default_rng(seed)
    base = feats[config.FEATURE_COLS].sample(n=min(n, len(feats)), random_state=seed).reset_index(drop=True)
    grid = np.asarray(bundle["score_grid"])
    pct_axis = np.linspace(0, 100, len(grid))
    res = {}
    for name, changes in PATTERNS.items():
        x = base.copy()
        for col, val in changes.items():
            x[col] = val * rng.uniform(0.9, 1.1, size=len(x)) if col not in ("verified_ratio", "rating_std") else val
        if "pct_five_star" in changes:
            x["pct_five_star"] = x["pct_five_star"].clip(upper=1.0)
        if "avg_rating" in changes:
            x["avg_rating"] = x["avg_rating"].clip(upper=5.0)
        raw = -bundle["model"].score_samples(x[bundle["feature_cols"]])
        pct = np.interp(raw, grid, pct_axis)
        res[name] = {
            "median_percentile": round(float(np.median(pct)), 2),
            "share_in_top_1pct": round(float((pct >= 99).mean()), 3),
            "share_in_top_5pct": round(float((pct >= 95).mean()), 3),
        }
    # control: unchanged real rows should spread out evenly (median near 50)
    raw = -bundle["model"].score_samples(base[bundle["feature_cols"]])
    res["control_unchanged_rows"] = {"median_percentile": round(float(np.median(np.interp(raw, grid, pct_axis))), 2)}
    return res


def main():
    feats = pd.read_parquet(config.FEATURES_PQ).dropna(subset=config.FEATURE_COLS)
    scores = pd.read_parquet(config.SCORES_PQ + ".parquet")
    bundle = joblib.load(config.MODEL_PATH)
    report = {"planted_check": planted_check(scores), "injection_check": injection_check(feats, bundle)}
    (Path(config.RESULTS) / "s03b_sanity_check.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
