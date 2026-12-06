#!/bin/bash
# FraudLens: complete setup in YOUR OWN AWS account, from CloudShell, in one command.
#
#   1. In CloudShell: Actions -> Upload file -> fraudlens.zip
#   2. unzip -q fraudlens.zip && bash fraudlens/deploy/fresh_setup.sh
#
# It creates (in the CloudShell region): an S3 bucket, an IAM role for EC2 (this bucket only, no delete; SSM),
# a security group (dashboard port 8501 from your IP), and one EC2 instance. At first boot the instance:
#   downloads Amazon Reviews 2023 Electronics (reviews + metadata) from Hugging Face straight into S3 raw/,
#   keeps reviews from 2022 onward as the working set, runs the whole pipeline, and starts the dashboard.
# Progress logs are copied to s3://<bucket>/results/logs/ every minute.
set -euo pipefail
cd "$(dirname "$0")/../.."          # folder that contains fraudlens/ and fraudlens.zip

REGION="${AWS_REGION:-$(aws configure get region || true)}"; REGION="${REGION:-ap-south-1}"
export AWS_DEFAULT_REGION="$REGION"
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
B="fraudlens-${ACCOUNT}"
TYPE="${TYPE:-m7i-flex.large}"
echo "Account $ACCOUNT  region $REGION  bucket $B  instance type $TYPE"

if [ -z "${MYIP:-}" ]; then
  read -r -p "Your public IP (open https://checkip.amazonaws.com in your browser): " MYIP
fi
[ -f fraudlens.zip ] || { echo "fraudlens.zip not found next to the fraudlens/ folder"; exit 1; }

echo "== S3 bucket"
if ! aws s3api head-bucket --bucket "$B" 2>/dev/null; then
  if [ "$REGION" = "us-east-1" ]; then aws s3api create-bucket --bucket "$B" >/dev/null
  else aws s3api create-bucket --bucket "$B" --create-bucket-configuration LocationConstraint="$REGION" >/dev/null; fi
fi
aws s3api put-public-access-block --bucket "$B" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3 cp fraudlens.zip "s3://$B/fraudlens.zip" --only-show-errors

echo "== IAM role for the instance"
cat > /tmp/trust.json <<'J'
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"ec2.amazonaws.com"},"Action":"sts:AssumeRole"}]}
J
cat > /tmp/s3.json <<J
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":["s3:ListBucket"],"Resource":"arn:aws:s3:::$B"},{"Effect":"Allow","Action":["s3:GetObject","s3:PutObject"],"Resource":"arn:aws:s3:::$B/*"}]}
J
aws iam create-role --role-name fraudlens-ec2-role --assume-role-policy-document file:///tmp/trust.json >/dev/null 2>&1 || true
aws iam put-role-policy --role-name fraudlens-ec2-role --policy-name fraudlens-bucket --policy-document file:///tmp/s3.json
aws iam attach-role-policy --role-name fraudlens-ec2-role --policy-arn arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore
aws iam create-instance-profile --instance-profile-name fraudlens-ec2-profile >/dev/null 2>&1 || true
aws iam add-role-to-instance-profile --instance-profile-name fraudlens-ec2-profile --role-name fraudlens-ec2-role 2>/dev/null || true

echo "== security group"
VPC=$(aws ec2 describe-vpcs --filters Name=isDefault,Values=true --query 'Vpcs[0].VpcId' --output text)
SG=$(aws ec2 describe-security-groups --filters Name=group-name,Values=fraudlens-sg Name=vpc-id,Values="$VPC" --query 'SecurityGroups[0].GroupId' --output text)
if [ "$SG" = "None" ]; then
  SG=$(aws ec2 create-security-group --group-name fraudlens-sg --description "FraudLens dashboard" --vpc-id "$VPC" --query GroupId --output text)
fi
aws ec2 authorize-security-group-ingress --group-id "$SG" --protocol tcp --port 8501 --cidr "$MYIP/32" >/dev/null 2>&1 || true

echo "== boot script"
sed -e "s|__BUCKET__|$B|g" -e "s|__REGION__|$REGION|g" fraudlens/deploy/userdata_fresh.sh > /tmp/userdata.sh

AMI=$(aws ssm get-parameter --name /aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id --query Parameter.Value --output text)
echo "waiting for the IAM role to be ready..."; sleep 15
IID=$(aws ec2 run-instances --image-id "$AMI" --instance-type "$TYPE" \
  --iam-instance-profile Name=fraudlens-ec2-profile --security-group-ids "$SG" \
  --block-device-mappings '[{"DeviceName":"/dev/sda1","Ebs":{"VolumeSize":40,"VolumeType":"gp3","DeleteOnTermination":true}}]' \
  --user-data file:///tmp/userdata.sh --metadata-options HttpTokens=required \
  --tag-specifications 'ResourceType=instance,Tags=[{Key=Name,Value=fraudlens}]' \
  --query 'Instances[0].InstanceId' --output text)
aws ec2 wait instance-running --instance-ids "$IID"
IP=$(aws ec2 describe-instances --instance-ids "$IID" --query 'Reservations[0].Instances[0].PublicIpAddress' --output text)

cat > fraudlens_info.txt <<EOF
BUCKET=$B
REGION=$REGION
INSTANCE=$IID
DASHBOARD=http://$IP:8501
EOF
echo
echo "================ DONE ================"
cat fraudlens_info.txt
echo "The instance now downloads the data and runs the pipeline (about 1-1.5 hours)."
echo "Check progress any time with:   bash fraudlens/deploy/status.sh"
