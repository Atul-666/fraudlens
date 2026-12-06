#!/bin/bash
# Run on the EC2 instance (as root via SSM): export the dashboard's data from PostgreSQL into a small
# SQLite snapshot (+ model), and put it in S3 as snapshot/fraudlens_snapshot.tar.gz for hosting elsewhere.
set -e
cd /home/ubuntu/fraudlens
curl -sSfL https://raw.githubusercontent.com/Atul-666/fraudlens/main/db/export_snapshot.py -o db/export_snapshot.py
chown ubuntu:ubuntu db/export_snapshot.py
rm -rf /tmp/snapshot && mkdir -p /tmp/snapshot && chown ubuntu:ubuntu /tmp/snapshot
sudo -u ubuntu bash -c 'set -a; source .env; set +a; .venv/bin/python db/export_snapshot.py --out /tmp/snapshot'
sudo -u ubuntu .venv/bin/python -c 'import sklearn, numpy, joblib; print("VERSIONS sklearn", sklearn.__version__, "numpy", numpy.__version__, "joblib", joblib.__version__)'
tar -C /tmp -czf /tmp/fraudlens_snapshot.tar.gz snapshot
ls -la /tmp/fraudlens_snapshot.tar.gz
aws s3 cp /tmp/fraudlens_snapshot.tar.gz s3://fraudlens-2026-grp/snapshot/fraudlens_snapshot.tar.gz --region ap-southeast-2 --only-show-errors
echo SNAPSHOT_UPLOADED
