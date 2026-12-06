# Viva notes

## 60-second pitch
"We took 25.9 GB of Amazon Electronics reviews and product metadata (McAuley Lab, 2023) and stored them untouched
in an S3 data lake. On one EC2 instance, PySpark cleans the 2022-onward working set (6.4 million reviews), joins
reviews to products on `parent_asin`, and builds 13 behaviour features per reviewer: bursts, rating patterns, verified-purchase ratio, duplicate text and
so on. An Isolation Forest scores how unusual each reviewer is, alongside five transparent rules. Results go into
PostgreSQL, and a LangGraph agent answers plain-English questions by choosing between SQL, model-scoring and chart
tools, inside a Streamlit dashboard. Of 120,919 reviewers with 5+ reviews, 4,399 (3.6%) are flagged as unusual."

## Likely questions
**No labels: how do you know it works?**
We don't claim accuracy. We (1) inspect the top-100 by hand (`results/top100_for_manual_inspection.csv`),
(2) run an injection check: push real reviewer rows into known fake patterns and confirm they score near the top
while unchanged rows sit at the 50th percentile, and (3) on synthetic data, planted fakes rank at the top and honest
super-fans don't get flagged. Real numbers: unchanged rows 48th percentile; injected bursts 99.8th, high-volume
97.8th, copy-paste 95.1st. Copy-paste is weakest for the model alone, which is why there is a duplicate-text rule.

**Why Isolation Forest and not Random Forest?**
Random Forest needs labels. Isolation Forest is unsupervised: it isolates points with random splits, and points
isolated in few splits are unusual.

**Why not use the rules as labels?**
Then the model would just be graded on reproducing our own rules (circular). Rules stay a separate, explainable signal.

**Is this really big data?**
21 GB of raw JSON reviews (43.9M ratings, 18.3M users) does not fit comfortably in a laptop's memory. Spark processes
it in partitions; Parquet makes the curated data a fraction of the size. Adding categories needs no redesign.

**Why only 2022 onward?**
Sir's 5–10 GB working-set limit, and cost. 2022+ reviews (3.1 GiB) plus metadata (4.9 GiB) is about 8 GiB. We cut by
date, not by random lines, so every reviewer's recent history is complete. The full raw data stays in S3.

**How long does it take?**
About 10 minutes end to end on a 2-vCPU, 8 GB instance: 5 min cleaning, 1.4 min features, 2 min aggregates;
the model itself takes 4 seconds because by then it's one row per reviewer (120,919 rows).

**Your top reviewer only has 5 reviews. Why is it #1?**
All 5 are 1-star, posted on the same day, on 5 different mini PCs from one brand (Beelink), 4 unverified, with
copy-pasted text, and their ratings are 3.3 stars below everyone else's. It looks like a coordinated attack on one
brand. We still call it "unusual", not proven fraud: the evidence reviews are shown so a human can judge.

**Which LLM, and what if it's down?**
Gemini 3.1 Flash-Lite on the free tier (Claude also supported). If it's busy or out of quota, the same tools answer in an
offline, templated mode with a note, so the demo doesn't hang.

**Why PostgreSQL between S3 and the app?**
The app and agent need millisecond answers over small, indexed tables, not scans of gigabytes of files.

**How do you stop the LLM from making things up or damaging data?**
It only answers from tool results; the SQL tool uses a database role that can only SELECT, with a 15-second timeout,
a keyword check and a row limit; every answer shows the SQL it ran.

**What about Lambda?**
Not used: one batch load run manually. Future work: an S3 upload event triggers a Lambda that validates the file and
starts the Spark job.

**Limitations?**
Flags mean unusual, not fraud; no seller ids (stores instead); one category; a super-fan can look unusual,
which is why a human reviews the top of the list.
