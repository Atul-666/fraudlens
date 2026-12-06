#!/bin/bash
# Run in CloudShell (Sydney). Creates: IAM role+profile (S3 read/write on this bucket only, no delete; SSM),
# security group (port 8501 from MYIP only), and one EC2 instance that runs deploy/userdata.sh at first boot.
set -e
export AWS_DEFAULT_REGION=ap-southeast-2
B=fraudlens-2026-grp
MYIP=${MYIP:?set MYIP to your public IP}
cat > /tmp/trust.json <<'J'
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"ec2.amazonaws.com"},"Action":"sts:AssumeRole"}]}
J
cat > /tmp/s3.json <<J
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":["s3:ListBucket"],"Resource":"arn:aws:s3:::$B"},{"Effect":"Allow","Action":["s3:GetObject","s3:PutObject"],"Resource":"arn:aws:s3:::$B/*"}]}
J
aws iam create-role --role-name fraudlens-ec2-role --assume-role-policy-document file:///tmp/trust.json >/dev/null 2>&1 || echo "role already exists"
aws iam put-role-policy --role-name fraudlens-ec2-role --policy-name fraudlens-bucket --policy-document file:///tmp/s3.json
aws iam attach-role-policy --role-name fraudlens-ec2-role --policy-arn arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore
aws iam create-instance-profile --instance-profile-name fraudlens-ec2-profile >/dev/null 2>&1 || echo "profile already exists"
aws iam add-role-to-instance-profile --instance-profile-name fraudlens-ec2-profile --role-name fraudlens-ec2-role 2>/dev/null || true
VPC=$(aws ec2 describe-vpcs --filters Name=isDefault,Values=true --query 'Vpcs[0].VpcId' --output text)
SG=$(aws ec2 describe-security-groups --filters Name=group-name,Values=fraudlens-sg Name=vpc-id,Values=$VPC --query 'SecurityGroups[0].GroupId' --output text)
if [ "$SG" = "None" ]; then
  SG=$(aws ec2 create-security-group --group-name fraudlens-sg --description "FraudLens dashboard" --vpc-id $VPC --query GroupId --output text)
  aws ec2 authorize-security-group-ingress --group-id $SG --protocol tcp --port 8501 --cidr $MYIP/32 >/dev/null
fi
AMI=$(aws ssm get-parameter --name /aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id --query Parameter.Value --output text)
echo "VPC=$VPC SG=$SG AMI=$AMI"
sleep 15
aws ec2 run-instances --image-id $AMI --instance-type ${TYPE:-m7i-flex.large} \
  --iam-instance-profile Name=fraudlens-ec2-profile --security-group-ids $SG \
  --block-device-mappings '[{"DeviceName":"/dev/sda1","Ebs":{"VolumeSize":40,"VolumeType":"gp3","DeleteOnTermination":true}}]' \
  --user-data file://fl_userdata.sh --metadata-options HttpTokens=required \
  --tag-specifications 'ResourceType=instance,Tags=[{Key=Name,Value=fraudlens}]' \
  --query 'Instances[0].[InstanceId,InstanceType,State.Name]' --output text
