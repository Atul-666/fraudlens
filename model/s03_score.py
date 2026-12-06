"""Step 3: Isolation Forest + transparent rules -> reviewer_scores.

There are NO fraud labels in this dataset, so we do not report accuracy. Output is a ranking; the top-N
are exported to CSV for manual inspection. Rule flags are kept as separate columns (and are never used as
"ground truth" to grade the model, because that would be circular).
"""
import json
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402
from model.scoring import RULE_COLS, apply_rules, build_reasons, suspicious_percentiles  # noqa: E402


def main():
    Path(config.RESULTS).mkdir(parents=True, exist_ok=True)
    feats = pd.read_parquet(config.FEATURES_PQ)
    feats = feats.dropna(subset=config.FEATURE_COLS).reset_index(drop=True)
    X = feats[config.FEATURE_COLS]

    model = IsolationForest(n_estimators=config.N_TREES, max_samples=256, contamination="auto",
                            random_state=config.RANDOM_STATE, n_jobs=-1)
    model.fit(X)
    score = -model.score_samples(X)  # higher = easier to isolate = more unusual

    scores = pd.DataFrame({"reviewer_id": feats["reviewer_id"], "anomaly_score": score})
    scores["anomaly_rank"] = scores["anomaly_score"].rank(ascending=False, method="first").astype(int)
    scores["anomaly_pct"] = (scores["anomaly_score"].rank(method="max") / len(scores) * 100).round(3)
    cutoff = np.percentile(score, 100 - config.CONTAMINATION_TOP_PCT)
    scores["model_flag"] = scores["anomaly_score"] >= cutoff

    rules = apply_rules(feats)
    scores = pd.concat([scores, rules], axis=1)
    scores["is_flagged"] = scores["model_flag"] | (scores["n_rules"] >= 2)
    scores["reasons"] = build_reasons(feats, suspicious_percentiles(feats))

    scores = scores.sort_values("anomaly_rank")
    scores.to_parquet(config.SCORES_PQ + ".parquet", index=False)

    # Save the model plus reference distributions so the agent can score a new/hypothetical profile later
    grid_q = np.linspace(0, 1, 1001)
    joblib.dump({
        "model": model, "feature_cols": config.FEATURE_COLS,
        "medians": X.median().to_dict(),
        "score_grid": np.quantile(score, grid_q).tolist(),
    }, config.MODEL_PATH)

    # Top-N for manual inspection (what we show in the report instead of an accuracy number)
    top = scores.head(100).merge(feats, on="reviewer_id")
    top.to_csv(Path(config.RESULTS) / "top100_for_manual_inspection.csv", index=False)

    summary = {
        "reviewers_scored": int(len(scores)),
        "model_flagged": int(scores["model_flag"].sum()),
        "rule_flag_counts": {c: int(scores[c].sum()) for c in RULE_COLS},
        "flagged_total": int(scores["is_flagged"].sum()),
        "flagged_by_both_model_and_2plus_rules": int((scores["model_flag"] & (scores["n_rules"] >= 2)).sum()),
    }
    (Path(config.RESULTS) / "s03_score_summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    print("\nTop 10:")
    print(top[["reviewer_id", "anomaly_score", "n_reviews", "max_reviews_one_day", "verified_ratio", "n_rules"]].head(10).to_string(index=False))


if __name__ == "__main__":
    main()
