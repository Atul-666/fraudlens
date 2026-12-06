# FraudLens

Suspicious-reviewer detection on **Amazon Reviews 2023 (Electronics)** with a big-data pipeline on AWS and a
conversational analyst agent on top.

**Live demo:** https://fraudlens-pqee9jdsdakcb6l5xi2etd.streamlit.app/
(free hosting: if it has been idle for a few days, click "wake up" and wait about 30 seconds)

> A flag means *unusual behaviour*, not proven fraud. The dataset has no fraud labels, so the project uses
> unsupervised anomaly detection (Isolation Forest) plus transparent rules, and reports a ranking that is
> inspected by hand instead of an accuracy score.

![architecture](docs/architecture.png)

![dashboard on the real data](docs/screenshots/real_1_overview.png)

More screenshots of the live dashboard and AI chat: `docs/screenshots/real_*.png` (older ones from synthetic test data are in `docs/screenshots/synthetic_test/`).

## What each part does

| Step | Code | Runs on | Output |
|---|---|---|---|
| 0. Raw data | already in `s3://fraudlens-2026-grp/raw/` (25.9 GiB) | S3 | untouched source of truth |
| Working set | `curated/reviews/Electronics_2022plus.jsonl` (3.1 GiB, made by the group) | S3 | all reviews from 2022-01 on; `scripts/sample_users.py` can cut it further by user |
| 1. Clean | `spark/s01_to_parquet.py` | EC2, PySpark | `processed/reviews`, `processed/metadata` (Parquet) |
| 2. Features | `spark/s02_build_features.py` | EC2, PySpark | `processed/reviewer_features` (one row per reviewer) |
| 3. Model | `model/s03_score.py` | EC2, scikit-learn | `results/reviewer_scores.parquet`, `isolation_forest.joblib`, top-100 CSV |
| 3b. Sanity check | `model/s03b_sanity_check.py` | EC2 | `results/s03b_sanity_check.json` |
| 4. Aggregates | `spark/s04_aggregates.py` | EC2, PySpark | product, store, monthly and evidence tables |
| 5. Load | `db/load.py` + `db/schema.sql` | EC2, PostgreSQL | query layer for the app |
| Agent | `agent/graph.py`, `agent/tools.py` | EC2, LangGraph + Gemini API (or Claude) | answers questions with tools |
| App | `app/streamlit_app.py` | EC2, Streamlit | dashboard + chat |

### Cleaning (step 1)
Drop rows missing `user_id` / `parent_asin` / `timestamp` / `rating`; keep reviews from the cutoff date (the real run
used the group's 2022+ file, so all of 2022-01 to 2023-09); drop exact
duplicates (same user, product, timestamp); add date, month, a text hash (for duplicate detection), review length
and a 200-character snippet. Metadata: one row per `parent_asin`, price cast to a number. Every step's row count is
saved and shown in the dashboard's "Cleaning funnel".

### Reviewer features (step 2), each tied to a suspicious behaviour
| Feature | Captures |
|---|---|
| `n_reviews`, `reviews_per_day` | too many reviews too fast |
| `max_reviews_one_day` | bursts |
| `avg_rating`, `rating_std`, `pct_five_star`, `pct_one_star` | uniform or extreme ratings |
| `verified_ratio` | unverified purchases |
| `avg_abs_dev_from_product` | out of step with everyone else's rating (needs the metadata join) |
| `dup_text_ratio` | copy-pasted text |
| `avg_review_len`, `avg_helpful_votes` | low-effort reviews nobody finds helpful |
| `top_store_share` | concentration on one store |

Only reviewers with 5+ reviews are scored (one review carries no behaviour signal).

### Model (step 3)
* **Isolation Forest** (300 trees): scores each reviewer by how few random splits it takes to isolate them.
  The top 1% get `model_flag`.
* **Rules** (thresholds in `config.py`): burst (10+ in a day), extreme ratings (95%+ five-star), low verified (≤10%),
  duplicate text (≥30%), high volume (3+/day).
* `is_flagged` = model flag **or** 2+ rules. Each reviewer gets plain-English reasons
  ("max_reviews_one_day=41, more extreme than 99.8% of reviewers").
* Rules are never used as labels to grade the model (that would be circular).

### Sanity check instead of accuracy (step 3b)
* **Injection check** (works on real data): copy real reviewer rows, push them into a known fake pattern
  (e.g. 30 unverified five-star reviews in one day), score them. Unchanged rows should land near the 50th
  percentile, injected ones near the top.
* **Planted check** (synthetic test data only): known fake accounts should rank at the top, honest super-fans should not.

**Real data (120,919 reviewers):** unchanged rows land at the **48th** percentile (as expected), while injected patterns
land at the **99.8th** (burst of unverified 5-star: 100% of them in the top 1%), **97.8th** (high-volume unverified:
99.5% in the top 5%) and **95.1st** (copy-pasted text: 52% in the top 5%, only 8% in the top 1%). Copy-paste is the
weakest signal for the model on its own, which is exactly why the `duplicate_text` rule exists alongside it.

(On the synthetic test data: all 32 planted fakes are in the top 50 of 581 reviewers, 10/10 of the top 10 are planted,
0 honest super-fans are model-flagged.)

### Agent (LangGraph)
`START → agent (the LLM decides) → tools → agent → … → END`. The LLM is Gemini when `GOOGLE_API_KEY` is set
(the live demo uses `gemini-3.1-flash-lite` on the free tier), otherwise Claude when `ANTHROPIC_API_KEY` is set. Tools:
1. `run_sql`: read-only SQL (a separate DB role that can only SELECT, plus a query check and a row limit)
2. `explain_reviewer`: re-scores a reviewer live with the saved model, returns reasons and example reviews
3. `score_profile`: "what if" scoring of a hypothetical reviewer
4. `make_chart`: runs a query and draws a chart in the chat
5. `dataset_overview`: headline numbers

Every answer shows the tool calls (and SQL) it used. Without an API key the chat runs in an offline, templated mode
that calls the same tools. If the LLM is busy or out of free quota, the question is answered by that offline mode with
a short note, so the chat never hangs (60-second timeout, one retry).


## Results on the real data (run of 2026-11-27, EC2 m7i-flex.large, 2 vCPU / 8 GB)

| | |
|---|---|
| Raw data lake (`raw/`) | 27.9 GB (25.9 GiB), 2 objects, untouched |
| Working set read by Spark | `curated/reviews/Electronics_2022plus.jsonl` (3.1 GiB) + metadata (4.9 GiB) |
| Reviews read → after cleaning | 6,437,307 → **6,360,680** (76,627 exact duplicates removed; no rows missing keys) |
| Products in metadata | 1,610,012 |
| Months covered | 2022-01 to 2023-09 (the dataset ends in Sept 2023, so the last months are partial) |
| Reviewers with 5+ reviews (scored) | **120,919** |
| Flagged by the model (top 1%) | 1,210 |
| Flagged in total (model or 2+ rules) | **4,399** (3.64% of scored reviewers); 416 caught by both |
| Reviews written by flagged reviewers | 76,528 (1.2% of all reviews) |
| Rules fired (reviewers) | high volume 9,856 · low verified 7,153 · duplicate text 4,332 · extreme ratings 3,602 · burst 2,582 |
| Reviewers by number of rules | 0: 97,868 · 1: 19,446 · 2: 2,925 · 3: 492 · 4: 187 · 5: 1 |
| Stores with most flagged reviewers | Amazon 790 · SAMSUNG 559 · SanDisk 506 · Amazon Basics 456 · Apple 424 |
| Highest flagged share (stores with 2,000+ reviews) | SMALLRIG 6.3% · Neewer 6.1% · K&F Concept 5.2% |
| Biggest rating inflation (products with 50+ reviews) | +0.26 stars (a kids' tablet: 3.32 with flagged reviewers vs 3.07 without) |
| Outputs | `processed/` 1.49 GB Parquet (74 files), `results/` 52 MB, PostgreSQL 172 MB |

**Pipeline time** (after the 2022+ file was in S3): download from S3 1 min · clean to Parquet 5 min · reviewer
features 1.4 min · Isolation Forest + rules 4 s · sanity check 1 s · aggregates 2 min · load PostgreSQL 11 s ·
copy back to S3 13 s. **About 10 minutes end to end.**

**What the top of the list looks like:** the single most unusual reviewer posted 5 one-star reviews on the same day
(2022-10-01), on 5 different mini PCs from one brand (Beelink), 4 of them unverified, with largely copy-pasted text.
That pattern looks like a coordinated negative-review attack on one brand. It is still only "unusual", not proven
fraud, which is why every flag shows its reasons and its evidence reviews.

## Live demo deployment
The dashboard runs on the EC2 instance as a systemd service (`fraudlens`) on port 8501. The security group allows
8501 only from the group's own IP addresses (no public access). The Gemini key lives only in the instance's `.env`
(mode 600), never in the repo. Updates were pushed via S3 + SSM Run Command, so no SSH port is open.


## Run the dashboard without AWS (hosted mode)
`snapshot/` holds a read-only copy of the real results (SQLite, compressed, made with `db/export_snapshot.py`)
plus the trained model. With no `DATABASE_URL` set, the app uses it automatically:

```bash
pip install -r app/requirements.txt
streamlit run app/streamlit_app.py
```

To deploy on Streamlit Community Cloud: New app → this repo, branch `main`, main file `app/streamlit_app.py`.
For the AI chat, add `GOOGLE_API_KEY` (and optionally `FRAUDLENS_GEMINI_MODEL = "gemini-3.1-flash-lite"`)
under the app's Settings → Secrets; without a key the chat runs in offline mode.

---

## Run it on AWS (your group's steps)

### 1. Launch EC2 (Sydney, `ap-southeast-2`, same region as the bucket)
* Ubuntu 24.04, **m7i-flex.large** (2 vCPU, 8 GB RAM; the largest type the AWS Free plan allows), **40 GB gp3** disk,
  `SPARK_DRIVER_MEMORY=5g`. On a paid account, t3.xlarge/m5.xlarge (16 GB) with `10g` is faster.
* Quickest route: run `deploy/launch.sh` in CloudShell (`MYIP=<your IP> bash deploy/launch.sh`). It creates a
  bucket-scoped IAM role (read/write, no delete), a security group (port 8501 from your IP only) and the instance,
  whose boot script (`deploy/userdata.sh`) installs everything, runs the pipeline and starts the dashboard.
* IAM role with S3 access to your bucket (the `ec2-s3-role` from before). No access keys.
* Security group: open 8501 (or SSH 22 for a tunnel) to **your own IP** only. Never to 0.0.0.0/0.

### 2. Copy the project and set up
```bash
scp -i key.pem fraudlens.zip ubuntu@<EC2-IP>:~      # or git clone your repo
ssh -i key.pem ubuntu@<EC2-IP>
unzip fraudlens.zip && cd fraudlens
bash scripts/ec2_setup.sh
nano .env          # check bucket, SAMPLE_PCT, add GOOGLE_API_KEY (free at aistudio.google.com) or ANTHROPIC_API_KEY
```

### 3. Run the pipeline (inside tmux)
```bash
tmux new -s fl
bash scripts/run_pipeline.sh 2>&1 | tee pipeline.log
```
On the 2022+ working set (6.4M reviews) this took about 10 minutes on m7i-flex.large. If Spark runs out of memory,
lower `SAMPLE_PCT` (e.g. 50) and rerun.

### 4. Open the app
```bash
bash scripts/run_app.sh                                           # on EC2
ssh -i key.pem -L 8501:localhost:8501 ubuntu@<EC2-IP>             # on your laptop, new terminal
```
Browse to http://localhost:8501.

### 5. Stop the instance when done
EC2 → Instances → **Stop**. It is the only thing using credits. Results are already copied to S3.

## Run it locally on synthetic data
Needs Java 17+, Python 3.11+, PostgreSQL (or set `DATABASE_URL=sqlite:///data/fraudlens.db`).
```bash
pip install -r requirements.txt
sudo -u postgres psql -f db/setup_roles.sql
bash scripts/run_local_demo.sh
streamlit run app/streamlit_app.py
```

## Repo layout
```
config.py              all settings (env-overridable)
spark/                 PySpark jobs: s01 clean, s02 features, s04 aggregates
model/                 s03 Isolation Forest + rules, s03b sanity check, scoring helpers
db/                    schema.sql, setup_roles.sql, load.py
agent/                 LangGraph graph + tools
app/                   Streamlit dashboard + chat
scripts/               EC2 setup, pipeline, app, sampling, local demo
tests/                 synthetic data generator, agent tests
docs/                  data card, cost report, viva notes, architecture, screenshots
```

## Changes from the proposal (say these openly)
* Dropped the Kaggle transaction data → no labels → unsupervised detection + rules, evaluated by sanity checks and
  manual inspection, not accuracy.
* "Flagged sellers" → flagged **stores**, products and reviewers (the data has no seller id).
* Lambda trigger not used: one batch load, run manually. Listed as future work.
* Processing runs on the 2022-onward working set (3.1 GiB of reviews + 4.9 GiB of metadata ≈ 8 GiB, inside the
  5–10 GB limit); the raw 25.9 GiB stays untouched in S3.
* The agent's LLM is Gemini (free tier) instead of only Claude, because it needs no paid credit for the demo.
