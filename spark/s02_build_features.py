"""Step 2: reviewer-level behaviour features (one row per reviewer).

Features and the suspicious behaviour each one captures:
  n_reviews, reviews_per_day ........ too many reviews too fast
  max_reviews_one_day ............... bursts (many reviews posted at once)
  avg_rating, rating_std ............ uniform ratings (always 5 stars => std near 0)
  pct_five_star, pct_one_star ....... extreme ratings
  verified_ratio .................... share of verified purchases (low is a warning sign)
  avg_abs_dev_from_product .......... how far their rating is from the product's average rating
  dup_text_ratio .................... copy-pasted reviews (1 - distinct texts / reviews)
  avg_review_len, avg_helpful_votes . low-effort text / nobody finds it helpful
  top_store_share, n_stores ......... concentration on one store or brand
Only reviewers with at least config.MIN_REVIEWS_TO_SCORE reviews are kept.
"""
import json
import sys
from pathlib import Path

from pyspark.sql import functions as F

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402
from spark.common import get_spark  # noqa: E402


def main():
    spark = get_spark("fraudlens-s02-features")
    reviews = spark.read.parquet(config.REVIEWS_PQ)
    meta = spark.read.parquet(config.META_PQ).select("parent_asin", "store", "average_rating")

    # Only reviewers with enough history; filtering first keeps the join small
    counts = reviews.groupBy("user_id").count().filter(F.col("count") >= config.MIN_REVIEWS_TO_SCORE).select("user_id")
    r = reviews.join(counts, "user_id", "inner").join(meta, "parent_asin", "left")
    r = r.withColumn("is_five", (F.col("rating") >= 5).cast("int")).withColumn("is_one", (F.col("rating") <= 1).cast("int"))
    r = r.withColumn("abs_dev", F.abs(F.col("rating") - F.col("average_rating")))
    r = r.withColumn("verified_i", F.col("verified_purchase").cast("int"))

    base = r.groupBy("user_id").agg(
        F.count("*").alias("n_reviews"),
        F.datediff(F.max("review_date"), F.min("review_date")).alias("span_days"),
        F.avg("rating").alias("avg_rating"),
        F.coalesce(F.stddev_pop("rating"), F.lit(0.0)).alias("rating_std"),
        F.avg("is_five").alias("pct_five_star"),
        F.avg("is_one").alias("pct_one_star"),
        F.avg("verified_i").alias("verified_ratio"),
        F.avg("abs_dev").alias("avg_abs_dev_from_product"),
        (1 - F.countDistinct("text_hash") / F.count("*")).alias("dup_text_ratio"),
        F.avg("review_len").alias("avg_review_len"),
        F.avg("helpful_vote").alias("avg_helpful_votes"),
        F.countDistinct("store").alias("n_stores"),
        F.min("review_date").alias("first_review_date"),
        F.max("review_date").alias("last_review_date"),
    )
    # reviews per day uses the active span (at least 1 day) so a one-day burst is not divided by zero
    base = base.withColumn("reviews_per_day", F.col("n_reviews") / F.greatest(F.col("span_days") + 1, F.lit(1)))

    per_day = r.groupBy("user_id", "review_date").count().groupBy("user_id").agg(F.max("count").alias("max_reviews_one_day"))

    store_share = (
        r.filter(F.col("store").isNotNull()).groupBy("user_id", "store").count()
        .groupBy("user_id").agg(F.max("count").alias("top_store_n"))
    )

    feats = (
        base.join(per_day, "user_id", "left")
        .join(store_share, "user_id", "left")
        .withColumn("top_store_share", F.coalesce(F.col("top_store_n") / F.col("n_reviews"), F.lit(0.0)))
        .drop("top_store_n")
        .withColumnRenamed("user_id", "reviewer_id")
    )
    for c in ("avg_abs_dev_from_product",):
        feats = feats.withColumn(c, F.coalesce(F.col(c), F.lit(0.0)))

    feats.write.mode("overwrite").parquet(config.FEATURES_PQ)
    n = spark.read.parquet(config.FEATURES_PQ).count()
    Path(config.RESULTS).mkdir(parents=True, exist_ok=True)
    (Path(config.RESULTS) / "s02_feature_stats.json").write_text(json.dumps({"reviewers_with_features": n}, indent=2))
    print(f"reviewers with features: {n:,}")
    spark.stop()


if __name__ == "__main__":
    main()
