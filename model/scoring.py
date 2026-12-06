"""Shared scoring helpers: rule flags, plain-English reasons, and on-demand scoring of a hypothetical profile."""
import operator

import numpy as np
import pandas as pd

import config

OPS = {">=": operator.ge, "<=": operator.le}
# Which direction of each feature is suspicious ("high" = large values, "low" = small values)
DIRECTION = {
    "n_reviews": "high", "reviews_per_day": "high", "max_reviews_one_day": "high",
    "avg_rating": "high", "rating_std": "low", "pct_five_star": "high", "pct_one_star": "high",
    "verified_ratio": "low", "avg_abs_dev_from_product": "high", "dup_text_ratio": "high",
    "avg_review_len": "low", "avg_helpful_votes": "low", "top_store_share": "high",
}
REASON_PCT = 0.97  # a feature is quoted as a reason when the reviewer is more extreme than 97% of others
RULE_COLS = [f"rule_{k}" for k in config.RULES]
MIN_N_FOR_RATIO_RULES = 10


def apply_rules(df: pd.DataFrame) -> pd.DataFrame:
    """Transparent threshold rules. Returns boolean rule_* columns plus n_rules."""
    out = pd.DataFrame(index=df.index)
    for name, (col, op, thr) in config.RULES.items():
        flag = OPS[op](df[col], thr)
        if name in ("extreme_ratings", "low_verified"):
            flag = flag & (df["n_reviews"] >= MIN_N_FOR_RATIO_RULES)
        out[f"rule_{name}"] = flag
    out["n_rules"] = out[RULE_COLS].sum(axis=1).astype(int)
    return out


def suspicious_percentiles(df: pd.DataFrame) -> pd.DataFrame:
    """For each feature: share of reviewers that are LESS suspicious on that feature (0..1)."""
    n = len(df)
    res = {}
    for col in config.FEATURE_COLS:
        if DIRECTION[col] == "high":
            res[col] = (df[col].rank(method="min") - 1) / n          # share strictly lower
        else:
            res[col] = 1 - df[col].rank(method="max") / n            # share strictly higher
    return pd.DataFrame(res, index=df.index)


def _fmt(col, v):
    return f"{v:.0f}" if col in ("n_reviews", "max_reviews_one_day", "avg_review_len") else (f"{v:.2f}")


def build_reasons(df: pd.DataFrame, pcts: pd.DataFrame, top_k: int = 3) -> pd.Series:
    reasons = []
    cols = config.FEATURE_COLS
    pv, vv = pcts[cols].to_numpy(), df[cols].to_numpy()
    for i in range(len(df)):
        order = np.argsort(-pv[i])[:top_k]
        parts = [f"{cols[j]}={_fmt(cols[j], vv[i][j])} (more extreme than {pv[i][j] * 100:.1f}% of reviewers)"
                 for j in order if pv[i][j] >= REASON_PCT]
        reasons.append("; ".join(parts) if parts else "no single feature stands out")
    return pd.Series(reasons, index=df.index)


def score_profile(bundle: dict, **features) -> dict:
    """Score a hypothetical reviewer with the saved model. Unspecified features default to the population median."""
    row = dict(bundle["medians"])
    unknown = [k for k in features if k not in row]
    if unknown:
        raise ValueError(f"unknown feature(s): {unknown}; valid: {list(row)}")
    row.update({k: float(v) for k, v in features.items() if v is not None})
    X = pd.DataFrame([row])[bundle["feature_cols"]]
    raw = -bundle["model"].score_samples(X)[0]
    grid = np.asarray(bundle["score_grid"])
    pct = float(np.interp(raw, grid, np.linspace(0, 100, len(grid))))
    rules = apply_rules(pd.DataFrame([row]))
    return {
        "anomaly_score": float(raw),
        "more_anomalous_than_pct_of_reviewers": round(pct, 2),
        "would_be_model_flagged": bool(pct >= 100 - config.CONTAMINATION_TOP_PCT),
        "rules_triggered": [c.replace("rule_", "") for c in RULE_COLS if bool(rules[c].iloc[0])],
        "features_used": {k: round(v, 3) for k, v in row.items()},
    }
