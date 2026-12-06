"""Central settings for FraudLens. Every value can be overridden with an environment variable,
so the same code runs on a laptop (small synthetic data) and on EC2 (real sample)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("FRAUDLENS_DATA_DIR", ROOT / "data"))

# Layered layout, mirrors the S3 plan: raw/ stays untouched, curated/ = cleaned Parquet, results/ = model output
RAW_REVIEWS = os.environ.get("FRAUDLENS_RAW_REVIEWS", str(DATA_DIR / "raw" / "reviews"))
RAW_META = os.environ.get("FRAUDLENS_RAW_META", str(DATA_DIR / "raw" / "metadata"))
CURATED = DATA_DIR / "curated"
RESULTS = DATA_DIR / "results"
REVIEWS_PQ = str(CURATED / "reviews")
META_PQ = str(CURATED / "metadata")
FEATURES_PQ = str(CURATED / "reviewer_features")
SCORES_PQ = str(RESULTS / "reviewer_scores")
MODEL_PATH = str(RESULTS / "isolation_forest.joblib")
AGG_DIR = RESULTS / "aggregates"

# Cleaning choices (agree the cutoff with your group; 1577836800000 = 2020-01-01 UTC in ms)
MIN_TIMESTAMP_MS = int(os.environ.get("FRAUDLENS_MIN_TS_MS", "1577836800000"))
# Keep this % of users (all of their reviews) to cap the working set, e.g. 30 for roughly 7 GB of the 21 GB file.
USER_SAMPLE_PCT = int(os.environ.get("FRAUDLENS_USER_SAMPLE_PCT", "100"))
# Reviewers with fewer reviews than this are not scored (one-review users carry no behaviour signal)
MIN_REVIEWS_TO_SCORE = int(os.environ.get("FRAUDLENS_MIN_REVIEWS", "5"))

# Model / flagging
CONTAMINATION_TOP_PCT = float(os.environ.get("FRAUDLENS_TOP_PCT", "1.0"))  # top x% most anomalous get model_flag
N_TREES = int(os.environ.get("FRAUDLENS_N_TREES", "300"))
RANDOM_STATE = 42
RULES = {  # transparent, human-readable thresholds
    "burst": ("max_reviews_one_day", ">=", 10),
    "extreme_ratings": ("pct_five_star", ">=", 0.95),      # also requires n_reviews >= 10
    "low_verified": ("verified_ratio", "<=", 0.10),         # also requires n_reviews >= 10
    "duplicate_text": ("dup_text_ratio", ">=", 0.30),
    "high_volume": ("reviews_per_day", ">=", 3.0),
}

# Spark
SPARK_MASTER = os.environ.get("SPARK_MASTER", "local[*]")
SPARK_DRIVER_MEMORY = os.environ.get("SPARK_DRIVER_MEMORY", "4g")
SPARK_SHUFFLE_PARTITIONS = os.environ.get("SPARK_SHUFFLE_PARTITIONS", "64")
SPARK_LOCAL_DIR = os.environ.get("SPARK_LOCAL_DIR", str(DATA_DIR / "spark_tmp"))

# Database (SQLite for local tests, PostgreSQL on EC2).
# Hosted mode (e.g. Streamlit Community Cloud): no DATABASE_URL set and a snapshot made by
# db/export_snapshot.py in snapshot/ -> the dashboard reads that SQLite file, read-only.
SNAPSHOT_DIR = ROOT / "snapshot"
SNAPSHOT_DB = SNAPSHOT_DIR / "fraudlens.db"
SNAPSHOT_GZ = SNAPSHOT_DIR / "fraudlens.db.gz"   # the repo ships it compressed (GitHub file-size limit)
if "DATABASE_URL" not in os.environ and not SNAPSHOT_DB.exists() and SNAPSHOT_GZ.exists():
    import gzip
    import shutil
    import tempfile
    _db = Path(tempfile.gettempdir()) / "fraudlens_snapshot.db"
    if not _db.exists() or _db.stat().st_mtime < SNAPSHOT_GZ.stat().st_mtime:
        _tmp = _db.with_suffix(".part")
        with gzip.open(SNAPSHOT_GZ, "rb") as fin, open(_tmp, "wb") as fout:
            shutil.copyfileobj(fin, fout, 1 << 20)
        _tmp.replace(_db)
    SNAPSHOT_DB = _db
HOSTED = "DATABASE_URL" not in os.environ and SNAPSHOT_DB.exists()
if HOSTED:
    DATABASE_URL = f"sqlite:///file:{SNAPSHOT_DB}?mode=ro&uri=true"
    if not Path(MODEL_PATH).exists() and (SNAPSHOT_DIR / "isolation_forest.joblib").exists():
        MODEL_PATH = str(SNAPSHOT_DIR / "isolation_forest.joblib")
else:
    DATABASE_URL = os.environ.get("DATABASE_URL", f"sqlite:///{DATA_DIR / 'fraudlens.db'}")

# Agent
LLM_MODEL = os.environ.get("FRAUDLENS_MODEL", "claude-sonnet-5-5")

FEATURE_COLS = [
    "n_reviews", "reviews_per_day", "max_reviews_one_day", "avg_rating", "rating_std",
    "pct_five_star", "pct_one_star", "verified_ratio", "avg_abs_dev_from_product",
    "dup_text_ratio", "avg_review_len", "avg_helpful_votes", "top_store_share",
]
