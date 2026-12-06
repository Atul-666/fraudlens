#!/bin/bash
# First-boot script for a fresh FraudLens instance (fresh_setup.sh fills in __BUCKET__ and __REGION__).
exec > /var/log/fraudlens-boot.log 2>&1
set -x
B=__BUCKET__
export AWS_DEFAULT_REGION=__REGION__
H=https://huggingface.co/datasets/McAuley-Lab/Amazon-Reviews-2023/resolve/main/raw

apt-get update -y
apt-get install -y unzip curl
curl -sS https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip -o /tmp/awscli.zip
unzip -q /tmp/awscli.zip -d /tmp && /tmp/aws/install

push_logs() {
  while true; do
    aws s3 cp /var/log/fraudlens-boot.log s3://$B/results/logs/boot.log --only-show-errors
    [ -f /home/ubuntu/fraudlens/pipeline.log ] && aws s3 cp /home/ubuntu/fraudlens/pipeline.log s3://$B/results/logs/pipeline.log --only-show-errors
    sleep 60
  done
}
push_logs &

echo "STAGE: ingest raw data from Hugging Face into S3"
aws s3 ls s3://$B/raw/reviews/Electronics.jsonl || \
  curl -sSfL "$H/review_categories/Electronics.jsonl" | aws s3 cp - s3://$B/raw/reviews/Electronics.jsonl --expected-size 23000000000
aws s3 ls s3://$B/raw/metadata/meta_Electronics.jsonl || \
  curl -sSfL "$H/meta_categories/meta_Electronics.jsonl" | aws s3 cp - s3://$B/raw/metadata/meta_Electronics.jsonl --expected-size 5500000000
aws s3 ls s3://$B/raw/ --recursive --human-readable --summarize

echo "STAGE: install"
cd /home/ubuntu
aws s3 cp s3://$B/fraudlens.zip . --only-show-errors
unzip -oq fraudlens.zip && chown -R ubuntu:ubuntu fraudlens && cd fraudlens
sudo -u ubuntu bash scripts/ec2_setup.sh
sudo -u ubuntu sed -i \
  -e "s|^S3_BUCKET=.*|S3_BUCKET=$B|" \
  -e "s|^AWS_DEFAULT_REGION=.*|AWS_DEFAULT_REGION=$AWS_DEFAULT_REGION|" \
  -e "s|^SAMPLE_PCT=.*|SAMPLE_PCT=100|" \
  -e "s|^SPARK_DRIVER_MEMORY=.*|SPARK_DRIVER_MEMORY=5g|" \
  -e "s|^SPARK_SHUFFLE_PARTITIONS=.*|SPARK_SHUFFLE_PARTITIONS=32|" .env
echo "STREAM_MIN_TS=1640995200000" | sudo -u ubuntu tee -a .env >/dev/null   # working set = reviews from 2022-01-01

echo "STAGE: pipeline"
sudo -u ubuntu bash -c 'bash scripts/run_pipeline.sh > pipeline.log 2>&1' && echo PIPELINE_OK || echo PIPELINE_FAILED

echo "STAGE: dashboard"
cat > /etc/systemd/system/fraudlens.service <<'UNIT'
[Unit]
Description=FraudLens dashboard
After=network-online.target postgresql.service
[Service]
User=ubuntu
WorkingDirectory=/home/ubuntu/fraudlens
ExecStart=/bin/bash /home/ubuntu/fraudlens/scripts/run_app.sh
Restart=on-failure
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now fraudlens
echo BOOT_DONE
sleep 5
aws s3 cp /var/log/fraudlens-boot.log s3://$B/results/logs/boot.log --only-show-errors
aws s3 cp /home/ubuntu/fraudlens/pipeline.log s3://$B/results/logs/pipeline.log --only-show-errors
