#!/usr/bin/env python3
"""Stream filter: keep ALL reviews of a fixed percentage of users (chosen by hashing user_id).

Why by user, not "first N lines": the model needs each reviewer's complete history (bursts, duplicates,
verified ratio). Cutting random lines would thin those histories and distort every feature.

Use it inside CloudShell without storing anything locally:
  aws s3 cp s3://BUCKET/raw/reviews/Electronics.jsonl - \
    | python3 sample_users.py --pct 30 \
    | aws s3 cp - s3://BUCKET/sample/reviews_sample.jsonl
"""
import argparse
import re
import sys
import zlib

PAT = re.compile(r'"user_id":\s*"([^"]+)"')
TS = re.compile(r'"timestamp":\s*(\d+)')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pct", type=int, default=30, help="percent of users to keep (1-100)")
    ap.add_argument("--min-ts", type=int, default=0, help="also drop reviews older than this Unix ms timestamp")
    a = ap.parse_args()
    kept = total = 0
    out = sys.stdout.buffer
    for line in sys.stdin.buffer:
        total += 1
        text = line.decode("utf-8", "ignore")
        m = PAT.search(text)
        if a.min_ts:
            t = TS.search(text)
            if not t or int(t.group(1)) < a.min_ts:
                continue
        if m and zlib.crc32(m.group(1).encode()) % 100 < a.pct:
            out.write(line)
            kept += 1
    sys.stderr.write(f"kept {kept:,} of {total:,} lines\n")


if __name__ == "__main__":
    main()
