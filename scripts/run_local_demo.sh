#!/usr/bin/env bash
# Full pipeline on small SYNTHETIC data (no AWS needed). Good for testing code changes on a laptop.
# Needs Java 17+, Python packages from requirements.txt, and a local PostgreSQL with db/setup_roles.sql applied
# (or set DATABASE_URL=sqlite:///data/fraudlens.db to skip PostgreSQL).
set -euo pipefail
cd "$(dirname "$0")/.."
export SPARK_DRIVER_MEMORY="${SPARK_DRIVER_MEMORY:-2g}"
export DATABASE_URL="${DATABASE_URL:-postgresql://fraudlens:fraudlens@localhost:5432/fraudlens}"
export DATABASE_URL_READONLY="${DATABASE_URL_READONLY:-postgresql://fraudlens_reader:reader@localhost:5432/fraudlens}"
PY="${PY:-python3}"
[ -f data/raw/planted_anomalies.json ] || $PY tests/make_synthetic_data.py --out data/raw
for s in spark/s01_to_parquet.py spark/s02_build_features.py model/s03_score.py model/s03b_sanity_check.py \
         spark/s04_aggregates.py db/load.py; do
  echo "== $s"; $PY "$s"
done
$PY -m pytest -q tests/
echo "Now:  streamlit run app/streamlit_app.py"
