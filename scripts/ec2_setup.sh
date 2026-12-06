#!/usr/bin/env bash
# One-time setup on a fresh Ubuntu 24.04 EC2 instance (Sydney, ap-southeast-2: same region as the bucket).
# Installs Java (for Spark), PostgreSQL, the AWS CLI, and the Python packages in a virtualenv.
#   bash scripts/ec2_setup.sh
set -euo pipefail
cd "$(dirname "$0")/.."

echo "== system packages"
sudo apt-get update -y
sudo apt-get install -y openjdk-17-jre-headless python3-venv python3-pip postgresql unzip curl tmux

echo "== AWS CLI v2 (uses the instance's IAM role; no access keys needed)"
if ! command -v aws >/dev/null; then
  curl -sS "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o /tmp/awscliv2.zip
  unzip -q /tmp/awscliv2.zip -d /tmp && sudo /tmp/aws/install
fi

echo "== Python virtualenv"
python3 -m venv .venv
.venv/bin/pip install --upgrade pip -q
.venv/bin/pip install -r requirements.txt -q

echo "== PostgreSQL database and roles"
sudo systemctl enable --now postgresql
if ! sudo -u postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='fraudlens'" | grep -q 1; then
  sudo -u postgres psql < db/setup_roles.sql   # stdin: postgres user cannot read files in /home/ubuntu
fi

echo "== env file"
[ -f .env ] || cp .env.example .env
echo
echo "Done. Next:  edit .env (bucket name, sample size, API key), then  bash scripts/run_pipeline.sh"
aws sts get-caller-identity >/dev/null 2>&1 && echo "AWS role OK" || echo "WARNING: no AWS role attached to this instance (S3 access will fail)"
