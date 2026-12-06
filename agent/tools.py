"""The agent's tools. Each tool returns plain data computed from PostgreSQL or the saved model,
so every number the chatbot says can be traced back to a query or a model call.

  1. run_sql            SQL tool: read-only SELECT over the curated tables
  2. explain_reviewer   model-inference tool: re-scores a reviewer with the saved Isolation Forest
  3. score_profile      model-inference tool: "what if" scoring of a hypothetical reviewer
  4. make_chart         summary/chart tool: runs a query and draws a chart for the UI
  5. dataset_overview   summary tool: headline numbers about the data and the pipeline
"""
import json
import os
import re
import sys
from functools import lru_cache
from pathlib import Path

import joblib
import pandas as pd
import plotly.express as px
from langchain_core.tools import tool
from sqlalchemy import create_engine, event, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402
from model.scoring import score_profile as _score_profile  # noqa: E402

MAX_ROWS = 200        # hard cap on rows a query may return
SHOW_ROWS = 40        # rows passed back to the LLM
FORBIDDEN = re.compile(r"\b(insert|update|delete|drop|alter|create|grant|revoke|truncate|copy|vacuum|"
                       r"comment|call|do|execute|prepare|listen|notify|set|reset|lock|pg_sleep|attach|detach|pragma)\b", re.I)

# Charts made during the current question; the UI collects and clears them.
CHART_SINK: list = []


@lru_cache(maxsize=1)
def reader_engine():
    """Read-only connection for the agent (separate DB role that can only SELECT)."""
    url = os.environ.get("DATABASE_URL_READONLY", config.DATABASE_URL)
    if not url.startswith("sqlite"):
        return create_engine(url, pool_pre_ping=True)
    # SQLite snapshot (hosted mode): opened read-only by the URL; add a 15-second limit per query.
    eng = create_engine(url, connect_args={"check_same_thread": False})

    started: dict[int, float] = {}

    @event.listens_for(eng, "connect")
    def _limit(dbapi_conn, _rec):
        import time
        key = id(dbapi_conn)
        dbapi_conn.set_progress_handler(
            lambda: 1 if time.monotonic() - started.get(key, time.monotonic()) > 15 else 0, 100_000)

    @event.listens_for(eng, "before_cursor_execute")
    def _start(conn, *_a):
        import time
        started[id(conn.connection.dbapi_connection)] = time.monotonic()
    return eng


def sql_dialect() -> str:
    url = os.environ.get("DATABASE_URL_READONLY", config.DATABASE_URL)
    return "SQLite" if url.startswith("sqlite") else "PostgreSQL"


@lru_cache(maxsize=1)
def model_bundle():
    return joblib.load(config.MODEL_PATH)


def _clean_sql(query: str) -> str:
    q = re.sub(r"--[^\n]*", " ", query)
    q = re.sub(r"/\*.*?\*/", " ", q, flags=re.S).strip().rstrip(";").strip()
    if ";" in q:
        raise ValueError("Only one SQL statement is allowed.")
    if not re.match(r"^(select|with)\b", q, re.I):
        raise ValueError("Only SELECT (or WITH ... SELECT) queries are allowed.")
    if FORBIDDEN.search(q):
        raise ValueError("Query contains a keyword that is not allowed in read-only mode.")
    if not re.search(r"\blimit\s+\d+", q, re.I):
        q = f"{q}\nLIMIT {MAX_ROWS}"
    return q


def query_df(query: str) -> tuple[pd.DataFrame, str]:
    q = _clean_sql(query)
    with reader_engine().connect() as conn:
        df = pd.read_sql(text(q), conn)
    return df.head(MAX_ROWS), q


def _records(df: pd.DataFrame, n: int = SHOW_ROWS) -> list[dict]:
    return json.loads(df.head(n).to_json(orient="records", date_format="iso", double_precision=4))


@tool
def run_sql(query: str) -> str:
    """Run ONE read-only SQL SELECT on the FraudLens PostgreSQL database and return the rows as JSON.
    Use it for lookups, rankings, counts and aggregates. Always add ORDER BY and a LIMIT."""
    try:
        df, q = query_df(query)
    except Exception as e:  # return the error so the LLM can fix its query
        return json.dumps({"error": str(e).split("\n")[0][:300]})
    return json.dumps({"sql": q, "row_count": len(df), "columns": list(df.columns),
                       "rows": _records(df), "truncated": len(df) > SHOW_ROWS}, default=str)


@tool
def explain_reviewer(reviewer_id: str) -> str:
    """Explain why a reviewer is (or is not) suspicious. Re-scores the reviewer live with the saved
    Isolation Forest model, and returns their features, percentile, rule flags, plain-English reasons,
    and up to 5 example reviews as evidence."""
    with reader_engine().connect() as conn:
        row = pd.read_sql(text("SELECT * FROM v_reviewer WHERE reviewer_id = :r"), conn, params={"r": reviewer_id})
        if row.empty:
            return json.dumps({"error": f"reviewer {reviewer_id} not found (only reviewers with at least "
                                        f"{config.MIN_REVIEWS_TO_SCORE} reviews are scored)"})
        ev = pd.read_sql(text("SELECT review_date, rating, verified_purchase, store, product_title, text_snippet "
                              "FROM flagged_reviews WHERE reviewer_id = :r ORDER BY review_date LIMIT 5"),
                         conn, params={"r": reviewer_id})
        total = conn.execute(text("SELECT count(*) FROM reviewer_scores")).scalar()
    b = model_bundle()
    r = row.iloc[0]
    live = _score_profile(b, **{c: float(r[c]) for c in b["feature_cols"]})
    rules = [c.replace("rule_", "") for c in row.columns if c.startswith("rule_") and bool(r[c])]
    return json.dumps({
        "reviewer_id": reviewer_id,
        "anomaly_rank": int(r["anomaly_rank"]), "out_of": int(total),
        "anomaly_percentile": float(r["anomaly_pct"]),
        "live_model_score": round(live["anomaly_score"], 4), "stored_score": round(float(r["anomaly_score"]), 4),
        "model_flag": bool(r["model_flag"]), "rules_triggered": rules, "is_flagged": bool(r["is_flagged"]),
        "reasons": r["reasons"],
        "features": {c: (round(float(r[c]), 3) if pd.notna(r[c]) else None) for c in b["feature_cols"]},
        "active_from": str(r["first_review_date"]), "active_to": str(r["last_review_date"]),
        "example_reviews": _records(ev, 5),
        "note": "A high score means unusual behaviour, not proof of fraud.",
    }, default=str)


@tool
def score_profile(n_reviews: float | None = None, reviews_per_day: float | None = None,
                  max_reviews_one_day: float | None = None, avg_rating: float | None = None,
                  rating_std: float | None = None, pct_five_star: float | None = None,
                  pct_one_star: float | None = None, verified_ratio: float | None = None,
                  avg_abs_dev_from_product: float | None = None, dup_text_ratio: float | None = None,
                  avg_review_len: float | None = None, avg_helpful_votes: float | None = None,
                  top_store_share: float | None = None) -> str:
    """Score a HYPOTHETICAL reviewer with the saved model ("what if someone posted 20 reviews in a day?").
    Ratios are 0..1. Any feature not given is set to the typical (median) reviewer value."""
    given = {k: v for k, v in locals().items() if v is not None}
    try:
        return json.dumps(_score_profile(model_bundle(), **given))
    except Exception as e:
        return json.dumps({"error": str(e)})


@tool
def make_chart(query: str, chart_type: str, x: str, y: str, title: str, color: str | None = None) -> str:
    """Draw a chart for the user. `query` is a read-only SELECT; `chart_type` is bar, line or scatter;
    `x`, `y` (and optional `color`) are column names from the query result. Returns a short data summary."""
    try:
        df, q = query_df(query)
        if df.empty:
            return json.dumps({"error": "query returned no rows"})
        for c in (x, y) + ((color,) if color else ()):
            if c not in df.columns:
                return json.dumps({"error": f"column '{c}' not in result; columns are {list(df.columns)}"})
        fn = {"bar": px.bar, "line": px.line, "scatter": px.scatter}.get(chart_type.lower(), px.bar)
        fig = fn(df, x=x, y=y, color=color, title=title, template="plotly_white",
                 color_discrete_sequence=["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17"])
        CHART_SINK.append({"title": title, "figure_json": fig.to_json(), "sql": q})
    except Exception as e:
        return json.dumps({"error": str(e).split("\n")[0][:300]})
    return json.dumps({"chart": title, "sql": q, "points": len(df), "preview": _records(df, 10)}, default=str)


@tool
def dataset_overview() -> str:
    """Headline numbers: how much data was processed, how many reviewers were scored and flagged,
    rule counts and the sanity-check results. Use it for 'summarize' or 'how big is the data' questions."""
    with reader_engine().connect() as conn:
        stats = {k: v for k, v in conn.execute(text("SELECT name, value FROM pipeline_stats"))}
        counts = conn.execute(text(
            "SELECT count(*) AS reviewers_scored, sum(CASE WHEN is_flagged THEN 1 ELSE 0 END) AS flagged, "
            "sum(CASE WHEN model_flag THEN 1 ELSE 0 END) AS model_flagged "
            "FROM reviewer_scores")).mappings().one()
        span = conn.execute(text("SELECT min(review_month) AS first_month, max(review_month) AS last_month, "
                                 "sum(n_reviews) AS reviews FROM monthly_trends")).mappings().one()
    stats = {k: (json.loads(v) if isinstance(v, str) else v) for k, v in stats.items()}
    return json.dumps({"counts": dict(counts), "review_period": dict(span), **stats}, default=str)


TOOLS = [run_sql, explain_reviewer, score_profile, make_chart, dataset_overview]
