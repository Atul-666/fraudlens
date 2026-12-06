#!/bin/bash
# Show FraudLens progress (run from the folder where you ran fresh_setup.sh).
set -a; source fraudlens_info.txt; set +a
export AWS_DEFAULT_REGION="$REGION"
echo "Instance: $(aws ec2 describe-instances --instance-ids "$INSTANCE" --query 'Reservations[0].Instances[0].[State.Name,PublicIpAddress]' --output text)"
echo "Dashboard: $DASHBOARD"
echo "--- stages reached:"
aws s3 cp "s3://$BUCKET/results/logs/boot.log" - 2>/dev/null | grep -E "^STAGE|PIPELINE_|BOOT_DONE" || echo "(instance still starting; try again in a minute)"
echo "--- latest pipeline lines:"
aws s3 cp "s3://$BUCKET/results/logs/pipeline.log" - 2>/dev/null | grep -E "^== |rows|Error|error" | tail -n 12 || true
