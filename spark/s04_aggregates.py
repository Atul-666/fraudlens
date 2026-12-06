"""Step 4: small, query-ready aggregate tables for PostgreSQL (what the dashboard and agent query).

Inputs : curated reviews + metadata (Parquet) and the reviewer scores from step 3.
Outputs (Parquet, in results/aggregates/):
  product_stats   one row per product: reviews, avg rating, share of reviews from flagged reviewers
  store_stats     one row per store: same, plus how many flagged reviewers touched it
  monthly_trends  one row per month: reviews, reviews by flagged reviewers, unverified share
  flagged_reviews every review written by a flagged reviewer (with a short text snippet) = evidence
"""
import sys
from pathlib import Path

from pyspark.sql import functions as F

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402
from spark.common import get_spark  # noqa: E402

MIN_REVIEWS_PRODUCT = 3  # products/stores with fewer reviews are too small to rank


def main():
    spark = get_spark("fraudlens-s04-aggregates")
    out = Path(config.AGG_DIR)
    reviews = spark.read.parquet(config.REVIEWS_PQ)
    meta = spark.read.parquet(config.META_PQ).select("parent_asin", "product_title", "store", "main_category",
                                                     "average_rating", "rating_number", "price")
    scores = (spark.read.parquet(config.SCORES_PQ + ".parquet")
              .select(F.col("reviewer_id").alias("user_id"), "is_flagged", "model_flag", "anomaly_score"))

    r = (reviews.join(scores, "user_id", "left")
         .withColumn("is_flagged", F.coalesce(F.col("is_flagged"), F.lit(False)))
         .withColumn("flag_i", F.col("is_flagged").cast("int"))
         .withColumn("unverified_i", (~F.col("verified_purchase")).cast("int"))
         .join(meta, "parent_asin", "left"))
    r.cache()

    product = (r.groupBy("parent_asin").agg(
        F.first("product_title", ignorenulls=True).alias("product_title"),
        F.first("store", ignorenulls=True).alias("store"),
        F.first("main_category", ignorenulls=True).alias("main_category"),
        F.first("average_rating", ignorenulls=True).alias("listed_avg_rating"),
        F.first("price", ignorenulls=True).alias("price"),
        F.count("*").alias("n_reviews"),
        F.round(F.avg("rating"), 3).alias("avg_rating"),
        F.sum("flag_i").alias("n_flagged_reviews"),
        F.countDistinct(F.when(F.col("is_flagged"), F.col("user_id"))).alias("n_flagged_reviewers"),
        F.round(F.avg("unverified_i"), 3).alias("unverified_share"),
        F.round(F.avg(F.when(~F.col("is_flagged"), F.col("rating"))), 3).alias("avg_rating_unflagged_only"),
    ).filter(F.col("n_reviews") >= MIN_REVIEWS_PRODUCT)
        .withColumn("flagged_share", F.round(F.col("n_flagged_reviews") / F.col("n_reviews"), 3))
        .withColumn("rating_inflation", F.round(F.col("avg_rating") - F.col("avg_rating_unflagged_only"), 3)))
    product.write.mode("overwrite").parquet(str(out / "product_stats"))

    store = (r.filter(F.col("store").isNotNull()).groupBy("store").agg(
        F.countDistinct("parent_asin").alias("n_products"),
        F.count("*").alias("n_reviews"),
        F.round(F.avg("rating"), 3).alias("avg_rating"),
        F.sum("flag_i").alias("n_flagged_reviews"),
        F.countDistinct(F.when(F.col("is_flagged"), F.col("user_id"))).alias("n_flagged_reviewers"),
        F.round(F.avg("unverified_i"), 3).alias("unverified_share"),
    ).filter(F.col("n_reviews") >= MIN_REVIEWS_PRODUCT)
        .withColumn("flagged_share", F.round(F.col("n_flagged_reviews") / F.col("n_reviews"), 3)))
    store.write.mode("overwrite").parquet(str(out / "store_stats"))

    monthly = (r.groupBy("review_month").agg(
        F.count("*").alias("n_reviews"),
        F.sum("flag_i").alias("n_flagged_reviews"),
        F.countDistinct("user_id").alias("n_reviewers"),
        F.round(F.avg("unverified_i"), 3).alias("unverified_share"),
        F.round(F.avg("rating"), 3).alias("avg_rating"),
    ).withColumn("flagged_share", F.round(F.col("n_flagged_reviews") / F.col("n_reviews"), 4))
        .orderBy("review_month"))
    monthly.write.mode("overwrite").parquet(str(out / "monthly_trends"))

    evidence = (r.filter(F.col("is_flagged")).select(
        F.col("user_id").alias("reviewer_id"), "parent_asin", "product_title", "store", "rating",
        "verified_purchase", "helpful_vote", "review_date", "title", "text_snippet"))
    evidence.write.mode("overwrite").parquet(str(out / "flagged_reviews"))

    for name in ("product_stats", "store_stats", "monthly_trends", "flagged_reviews"):
        print(f"{name}: {spark.read.parquet(str(out / name)).count():,} rows")
    spark.stop()


if __name__ == "__main__":
    main()
