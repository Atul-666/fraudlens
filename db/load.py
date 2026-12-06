"""Step 5: load features, scores, aggregates and pipeline stats into PostgreSQL.

Uses COPY on PostgreSQL (fast for millions of rows); falls back to pandas.to_sql for SQLite test runs.
Usage:  DATABASE_URL=postgresql://fraudlens:fraudlens@localhost:5432/fraudlens python db/load.py
"""
import io
import json
import sys
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402

SCHEMA = Path(__file__).with_name("schema.sql")
CHUNK = 200_000


def table_sources():
    agg = Path(config.AGG_DIR)
    return [  # order matters (foreign keys)
        ("reviewer_features", config.FEATURES_PQ),
        ("reviewer_scores", config.SCORES_PQ + ".parquet"),
        ("product_stats", agg / "product_stats"),
        ("store_stats", agg / "store_stats"),
        ("monthly_trends", agg / "monthly_trends"),
        ("flagged_reviews", agg / "flagged_reviews"),
    ]


def copy_df(raw_conn, table: str, df: pd.DataFrame):
    """Bulk insert with PostgreSQL COPY (psycopg 3)."""
    cols = ",".join(df.columns)
    with raw_conn.cursor() as cur:
        with cur.copy(f"COPY {table} ({cols}) FROM STDIN WITH (FORMAT csv, NULL '\\N')") as cp:
            for start in range(0, len(df), CHUNK):
                buf = io.StringIO()
                df.iloc[start:start + CHUNK].to_csv(buf, index=False, header=False, na_rep="\\N")
                cp.write(buf.getvalue())


def main():
    engine = create_engine(config.DATABASE_URL)
    is_pg = engine.dialect.name == "postgresql"
    if is_pg:  # run the DDL through the raw driver (no parameter parsing)
        raw = engine.raw_connection()
        try:
            with raw.cursor() as cur:
                cur.execute(SCHEMA.read_text())
            raw.commit()
        finally:
            raw.close()

    for table, src in table_sources():
        df = pd.read_parquet(src)
        if is_pg:
            with engine.connect() as c:  # keep only columns that exist in the table, in table order
                cols = [r[0] for r in c.execute(text(
                    "SELECT column_name FROM information_schema.columns WHERE table_name=:t ORDER BY ordinal_position"),
                    {"t": table})]
            df = df[[c for c in cols if c in df.columns]]
            raw = engine.raw_connection()
            try:
                copy_df(raw, table, df)
                raw.commit()
            finally:
                raw.close()
        else:
            df.to_sql(table, engine, if_exists="replace", index=False, chunksize=10_000)
        print(f"{table:<18} {len(df):>10,} rows")

    stats = {p.stem: json.loads(p.read_text()) for p in Path(config.RESULTS).glob("s0*.json")}
    rows = pd.DataFrame({"name": list(stats), "value": [json.dumps(v) for v in stats.values()]})
    with engine.begin() as conn:
        if is_pg:
            for name, val in zip(rows["name"], rows["value"]):
                conn.execute(text("INSERT INTO pipeline_stats (name, value) VALUES (:n, CAST(:v AS JSONB))"),
                             {"n": name, "v": val})
        else:
            rows.to_sql("pipeline_stats", conn, if_exists="replace", index=False)
            conn.exec_driver_sql("DROP VIEW IF EXISTS v_reviewer")
            conn.exec_driver_sql("CREATE VIEW v_reviewer AS SELECT f.*, s.anomaly_score, s.anomaly_rank, "
                                 "s.anomaly_pct, s.model_flag, s.n_rules, s.is_flagged, s.rule_burst, "
                                 "s.rule_extreme_ratings, s.rule_low_verified, s.rule_duplicate_text, "
                                 "s.rule_high_volume, s.reasons FROM reviewer_features f "
                                 "JOIN reviewer_scores s USING (reviewer_id)")
            conn.exec_driver_sql("CREATE TABLE IF NOT EXISTS chat_sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                                 "session_id TEXT, role TEXT, content TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
    print(f"pipeline_stats     {len(rows):>10,} rows")
    if is_pg:
        with engine.begin() as conn:
            conn.exec_driver_sql("ANALYZE")


if __name__ == "__main__":
    main()
