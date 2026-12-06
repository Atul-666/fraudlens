# Data card: FraudLens

## Source
**Amazon Reviews 2023**, McAuley Lab, UC San Diego. Hou, Y., Li, J., He, Z., Yan, A., Chen, X., McAuley, J. (2024).
*Bridging Language and Items for Retrieval and Recommendation.* arXiv:2403.03952.
Hugging Face: https://huggingface.co/datasets/McAuley-Lab/Amazon-Reviews-2023 · Site: https://amazon-reviews-2023.github.io/

**License:** the dataset page states no license. We treat it as a public research release, use it for academic
purposes only, and note that review text was written by Amazon users. (The proposal said "open-license only";
this is the honest correction.)

## Files in S3 (`s3://fraudlens-2026-grp`, region ap-southeast-2)
| Object | Size | Downloaded from |
|---|---|---|
| `raw/reviews/Electronics.jsonl` | 22,616,233,652 bytes (21.1 GiB) | `…/resolve/main/raw/review_categories/Electronics.jsonl` |
| `raw/metadata/meta_Electronics.jsonl` | ≈5,246,144,134 bytes (4.9 GiB), confirm with `aws s3 ls` | `…/resolve/main/raw/meta_categories/meta_Electronics.jsonl` |
| **Total** | **25.9 GiB, 2 objects** (verified 2026-10-16 with `aws s3 ls --recursive --summarize`) | |
| `curated/reviews/Electronics_2022plus.jsonl` | 3.1 GiB | reviews from 2022 onward, made by the group on 2026-10-23 |
| `curated/metadata/meta_Electronics.jsonl` | 4.9 GiB | copy of the metadata, made by the group on 2026-10-23 |
| Bucket total on 2026-11-27 | 33.9 GiB, 4 objects | |
| `processed/` | 1.49 GB, 74 Parquet files | cleaned reviews, metadata, reviewer features (written by the pipeline) |
| `results/` | 52 MB, 80 files | scores, model, aggregates, sanity check, logs |

Uploaded by streaming `curl … | aws s3 cp -` from CloudShell (no local copy).

## Scale (Electronics, from the dataset page)
18.3M users · 1.6M items · 43.9M ratings · 1996–2023.
Working set used (2022-01 to 2023-09): 6,437,307 reviews read → **6,360,680 after cleaning** (76,627 exact
duplicates removed, no rows missing keys). 1,610,012 products in the metadata. **120,919 reviewers** have 5+ reviews
and are scored. Source: `results/s01_cleaning_stats.json`, `results/s03_score_summary.json`.

## Schema
**Reviews:** rating, title, text, images, asin, parent_asin, user_id, timestamp (Unix ms), helpful_vote, verified_purchase
**Metadata:** main_category, title, average_rating, rating_number, features, description, price, images, videos, store,
categories, details, parent_asin, bought_together
**Join key:** `parent_asin`

## Processing choices
* Keep reviews from 2022-01-01 onward (the group's curated file); the dataset ends in September 2023.
* No further sampling was needed: the 2022+ reviews (3.1 GiB) plus metadata (4.9 GiB) fit the 5–10 GB working-set
  limit. `scripts/sample_users.py` can sample by **user** (never by line) if a bigger slice is used later.
* Only reviewers with 5+ reviews are scored.

## Limitations
* No fraud labels; flags mean "unusual", not proven fake.
* No seller id; `store` is used instead.
* `average_rating` in metadata includes the reviewer's own rating (small bias in `avg_abs_dev_from_product`).
* One category (Electronics) only, and only 2022-01 to 2023-09; the last few months are partial.
* A reviewer with only 5 reviews can rank as "unusual" (e.g. all 1-star), which may be a real unhappy customer.
* Reviewer ids are anonymised by the dataset authors; we do not try to identify anyone.
