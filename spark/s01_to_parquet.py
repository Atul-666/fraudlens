"""Step 1: raw JSONL -> cleaned Parquet (reviews and product metadata).

Cleaning rules (each one is counted and printed, so they can be quoted in the report):
  1. drop rows missing user_id / parent_asin / timestamp / rating
  2. keep reviews on or after the cutoff (config.MIN_TIMESTAMP_MS)
  3. optionally keep only a % of users, with ALL of their reviews (config.USER_SAMPLE_PCT)
  4. drop exact duplicate reviews (same user, product, timestamp)
  5. add review_date / review_month, a hash of the review text, and review length
  6. metadata: one row per parent_asin, price cast to a number when possible
"""
import json
import sys
from pathlib import Path

from pyspark.sql import functions as F
from pyspark.sql import types as T

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402
from spark.common import get_spark  # noqa: E402

# Explicit schemas: reading 20+ GB of JSON with schema inference would need a full extra pass.
REVIEW_SCHEMA = T.StructType([
    T.StructField("rating", T.DoubleType()),
    T.StructField("title", T.StringType()),
    T.StructField("text", T.StringType()),
    T.StructField("parent_asin", T.StringType()),
    T.StructField("user_id", T.StringType()),
    T.StructField("timestamp", T.LongType()),
    T.StructField("helpful_vote", T.LongType()),
    T.StructField("verified_purchase", T.BooleanType()),
])
META_SCHEMA = T.StructType([
    T.StructField("parent_asin", T.StringType()),
    T.StructField("title", T.StringType()),
    T.StructField("store", T.StringType()),
    T.StructField("main_category", T.StringType()),
    T.StructField("average_rating", T.DoubleType()),
    T.StructField("rating_number", T.LongType()),
    T.StructField("price", T.StringType()),
])


def main():
    spark = get_spark("fraudlens-s01-to-parquet")
    stats = {}

    # ---------- reviews ----------
    raw = spark.read.schema(REVIEW_SCHEMA).json(config.RAW_REVIEWS)
    stats["raw_rows"] = raw.count()

    df = raw.dropna(subset=["user_id", "parent_asin", "timestamp", "rating"])
    stats["after_drop_missing_keys"] = df.count()

    df = df.filter(F.col("timestamp") >= config.MIN_TIMESTAMP_MS)
    stats["after_date_cutoff"] = df.count()

    if config.USER_SAMPLE_PCT < 100:
        df = df.filter(F.abs(F.crc32(F.col("user_id"))) % 100 < config.USER_SAMPLE_PCT)
        stats["after_user_sample"] = df.count()

    df = df.dropDuplicates(["user_id", "parent_asin", "timestamp"])
    stats["after_dedup"] = df.count()

    ts = (F.col("timestamp") / 1000).cast("timestamp")
    df = (
        df.withColumn("review_date", F.to_date(ts))
        .withColumn("review_month", F.date_format(ts, "yyyy-MM"))
        .withColumn("review_year", F.year(ts))
        .withColumn("text_hash", F.sha2(F.lower(F.trim(F.coalesce(F.col("text"), F.lit("")))), 256))
        .withColumn("review_len", F.length(F.coalesce(F.col("text"), F.lit(""))))
        # keep only a short snippet so the agent can quote evidence; full text stays in S3 raw/
        .withColumn("text_snippet", F.substring(F.coalesce(F.col("text"), F.lit("")), 1, 200))
        .drop("text")
    )
    df.write.mode("overwrite").partitionBy("review_year").parquet(config.REVIEWS_PQ)

    # ---------- metadata ----------
    meta = spark.read.schema(META_SCHEMA).json(config.RAW_META)
    stats["meta_raw_rows"] = meta.count()
    meta = (
        meta.dropna(subset=["parent_asin"])
        .dropDuplicates(["parent_asin"])
        .withColumn("price", F.expr("try_cast(price as double)"))
        .withColumnRenamed("title", "product_title")
    )
    stats["meta_products"] = meta.count()
    meta.write.mode("overwrite").parquet(config.META_PQ)

    Path(config.RESULTS).mkdir(parents=True, exist_ok=True)
    (Path(config.RESULTS) / "s01_cleaning_stats.json").write_text(json.dumps(stats, indent=2))
    print(json.dumps(stats, indent=2))
    spark.stop()


if __name__ == "__main__":
    main()
