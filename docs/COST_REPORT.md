# Cost report (fill in the "Actual" column before submission)

Account: AWS Free plan (credits), region ap-southeast-2. Proposal estimate: **under $20** total.

| Item | How it's billed | Estimate | Actual |
|---|---|---|---|
| S3 storage: 25.9 GiB raw + 8 GiB curated + 1.5 GB processed + 52 MB results ≈ 35.5 GB | per GB-month | well under $1/month | |
| S3 requests / transfer in | per request; transfer in is free | ~$0 | |
| CloudShell (ingestion) | no charge for CloudShell itself | $0 | |
| EC2 m7i-flex.large (Free plan eligible), running since 2026-11-27 for the demo | per hour, **stop** afterwards | Free plan hours / credits | |
| EBS 40 GB gp3 (exists while instance exists, even stopped) | per GB-month | a few dollars/month; delete with the instance at the end | |
| Gemini API (`gemini-3.1-flash-lite`, free tier) | free tier, about 15 requests/min and 500/day | $0 | $0 |
| **Total** | | **< $20** | |

## Where to get the actual numbers
* AWS console → **Billing and Cost Management → Bills** (or Cost Explorer), filter by service.
* **Credits** page shows how much of the Free plan credit was used.
* Google AI Studio → Usage / Rate limit, for the Gemini API (free tier, so $0).

## What kept cost down
* Raw data streamed straight into S3 from CloudShell; no EC2 needed for ingestion.
* One EC2 box runs Spark **and** PostgreSQL (no RDS, no EMR).
* EC2 stopped whenever not in use; results synced to S3 so the box can be terminated.
* Processing the 2022+ working set (≈8 GiB) instead of the full 21 GB review file; the whole pipeline ran in
  about 10 minutes, so the instance was barely used for compute.
* A free-tier LLM for the agent.
* $10 budget alarm.

## End-of-project cleanup
Terminate the EC2 instance and delete its EBS volume. Decide whether to keep the S3 bucket.
On the Free plan the account closes after 6 months or when credits run out; keep code and this report in GitHub.
