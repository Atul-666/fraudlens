"""Export the PostgreSQL results into one small SQLite file (+ the model) for hosting the dashboard
without a database server, e.g. on Streamlit Community Cloud.

    python db/export_snapshot.py --out snapshot            # reads DATABASE_URL (PostgreSQL)

Writes snapshot/fraudlens.db and copies the Isolation Forest model to snapshot/isolation_forest.joblib.
Products with fewer than --min-product-reviews reviews are left out to keep the file small.
"""
import argparse
import json
from decimal import Decimal
import os
import shutil
import sqlite3
import sys
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402

BOOL_COLS = {"model_flag", "is_flagged", "rule_burst", "rule_extreme_ratings", "rule_low_verified",
             "rule_duplicate_text", "rule_high_volume", "verified_purchase"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="snapshot")
    ap.add_argument("--min-product-reviews", type=int, default=10)
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    db = out / "fraudlens.db"
    if db.exists():
        db.unlink()

    src = create_engine(os.environ.get("DATABASE_URL", config.DATABASE_URL))
    queries = {
        "reviewer_features": "SELECT * FROM reviewer_features",
        "reviewer_scores": "SELECT * FROM reviewer_scores",
        "store_stats": "SELECT * FROM store_stats",
        "monthly_trends": "SELECT * FROM monthly_trends",
        "product_stats": f"SELECT * FROM product_stats WHERE n_reviews >= {a.min_product_reviews}",
        "flagged_reviews": "SELECT * FROM flagged_reviews",
        "pipeline_stats": "SELECT name, value FROM pipeline_stats",
    }
    con = sqlite3.connect(db)
    for name, sql in queries.items():
        df = pd.read_sql(sql, src)
        for c in df.columns:
            if c in BOOL_COLS or df[c].dtype == bool:
                df[c] = df[c].fillna(False).astype(int)
            elif "datetime" in str(df[c].dtype):
                df[c] = df[c].dt.strftime("%Y-%m-%d")
            elif df[c].dtype == object and df[c].notna().any():
                first = df[c].dropna().iloc[0]
                if isinstance(first, (dict, list)):
                    df[c] = df[c].map(lambda v: json.dumps(v) if v is not None else None)
                elif isinstance(first, Decimal):
                    df[c] = df[c].astype(float)
                elif not isinstance(first, str):          # dates and other objects
                    df[c] = df[c].map(lambda v: None if v is None else str(v))
        df.to_sql(name, con, index=False)
        print(f"{name}: {len(df):,} rows")

    con.executescript("""
        CREATE INDEX ix_scores_id ON reviewer_scores(reviewer_id);
        CREATE INDEX ix_feat_id ON reviewer_features(reviewer_id);
        CREATE INDEX ix_flagged_rev ON flagged_reviews(reviewer_id);
        CREATE INDEX ix_prod_n ON product_stats(n_reviews);
        CREATE INDEX ix_store_n ON store_stats(n_reviews);
        CREATE VIEW v_reviewer AS
        SELECT f.*, s.anomaly_score, s.anomaly_rank, s.anomaly_pct, s.model_flag, s.n_rules, s.is_flagged,
               s.rule_burst, s.rule_extreme_ratings, s.rule_low_verified, s.rule_duplicate_text,
               s.rule_high_volume, s.reasons
        FROM reviewer_features f JOIN reviewer_scores s USING (reviewer_id);
    """)
    con.commit()
    con.execute("VACUUM")
    con.close()
    if Path(config.MODEL_PATH).exists():
        shutil.copy(config.MODEL_PATH, out / "isolation_forest.joblib")
    for f in sorted(out.iterdir()):
        print(f"{f.name}: {f.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
