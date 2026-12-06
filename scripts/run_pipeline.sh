#!/usr/bin/env bash
# Run the whole FraudLens pipeline on EC2:
#   S3 raw -> (user sample) -> local disk -> Spark clean/features -> Isolation Forest -> aggregates
#   -> PostgreSQL, and copy outputs back to S3 under processed/ and results/.
#   Nothing in the bucket is ever deleted or overwritten outside those two prefixes.
#
#   bash scripts/run_pipeline.sh            # full run
#   SKIP_DOWNLOAD=1 bash scripts/run_pipeline.sh   # reuse raw files already on disk
#
# Settings come from .env (see .env.example). Run inside tmux so a dropped connection doesn't stop it.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; source .env; set +a
PY="${PY:-.venv/bin/python}"
DATA="${FRAUDLENS_DATA_DIR:-data}"
S3="s3://${S3_BUCKET}"
log() { echo; echo "== $(date '+%H:%M:%S') $*"; }

mkdir -p "$DATA/raw/reviews" "$DATA/raw/metadata"

if [ -z "${SKIP_DOWNLOAD:-}" ]; then
  # Reviews: keep ALL reviews of SAMPLE_PCT% of users (sampling by user keeps each history complete).
  # Streams S3 -> filter -> local disk, so the full 21 GB never has to sit on the instance.
  if [ "${SAMPLE_PCT}" -ge 100 ] && [ -z "${STREAM_MIN_TS:-}" ]; then
    log "downloading all reviews from $S3/$S3_REVIEWS_KEY (no sampling)"
    aws s3 cp "$S3/$S3_REVIEWS_KEY" "$DATA/raw/reviews/reviews_sample.jsonl"
  else
    log "downloading reviews sample (${SAMPLE_PCT}% of users, from ts ${STREAM_MIN_TS:-0}) from $S3/$S3_REVIEWS_KEY"
    aws s3 cp "$S3/$S3_REVIEWS_KEY" - | $PY scripts/sample_users.py --pct "$SAMPLE_PCT" --min-ts "${STREAM_MIN_TS:-0}" > "$DATA/raw/reviews/reviews_sample.jsonl"
    # Keep the working set in S3 too, so the group can show the 5-10 GB data actually processed
    aws s3 cp "$DATA/raw/reviews/reviews_sample.jsonl" "$S3/sample/reviews_working_set.jsonl"
  fi
  log "downloading product metadata"
  aws s3 cp "$S3/$S3_META_KEY" "$DATA/raw/metadata/"
  ls -lh "$DATA/raw/reviews" "$DATA/raw/metadata"
fi

log "step 1: clean JSONL -> Parquet";         $PY spark/s01_to_parquet.py
log "step 2: reviewer features";              $PY spark/s02_build_features.py
log "step 3: Isolation Forest + rules";       $PY model/s03_score.py
log "step 3b: sanity check";                  $PY model/s03b_sanity_check.py
log "step 4: aggregates";                     $PY spark/s04_aggregates.py
log "step 5: load PostgreSQL";                $PY db/load.py

log "copy outputs back to S3 (processed/ and results/; no deletes)"
aws s3 sync "$DATA/curated" "$S3/processed" --exclude "*.crc" --only-show-errors
aws s3 sync "$DATA/results" "$S3/results" --exclude "*.crc" --only-show-errors
aws s3 ls "$S3" --recursive --human-readable --summarize | tail -3

log "done. Start the app with:  bash scripts/run_app.sh"
