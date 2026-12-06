#!/bin/bash
# EC2 first-boot script: installs everything, waits for fraudlens.zip in S3, runs the pipeline, starts the app.
exec > /var/log/fraudlens-boot.log 2>&1
set -x
B=fraudlens-2026-grp
export AWS_DEFAULT_REGION=ap-southeast-2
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
cd /home/ubuntu
for i in $(seq 1 360); do
  aws s3 cp s3://$B/fraudlens.zip . --only-show-errors && break
  echo "waiting for s3://$B/fraudlens.zip"; sleep 20
done
unzip -oq fraudlens.zip && chown -R ubuntu:ubuntu fraudlens && cd fraudlens
sudo -u ubuntu bash scripts/ec2_setup.sh
sudo -u ubuntu sed -i -e 's|^S3_REVIEWS_KEY=raw/reviews/Electronics.jsonl|S3_REVIEWS_KEY=curated/reviews/Electronics_2022plus.jsonl|' -e 's|^SAMPLE_PCT=30|SAMPLE_PCT=100|' .env
sudo -u ubuntu sed -i -e "s|^SPARK_DRIVER_MEMORY=10g|SPARK_DRIVER_MEMORY=5g|" -e "s|^SPARK_SHUFFLE_PARTITIONS=64|SPARK_SHUFFLE_PARTITIONS=32|" .env
sudo -u ubuntu bash -c 'bash scripts/run_pipeline.sh > pipeline.log 2>&1' && echo PIPELINE_OK || echo PIPELINE_FAILED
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
