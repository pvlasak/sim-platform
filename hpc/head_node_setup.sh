#!/bin/bash
# head_node_setup.sh — ParallelCluster OnNodeConfigured action for the head node.
# Runs once, as root, when the head node is ready:
#   head_node_setup.sh <scripts_s3_uri> <api_url> <token_parameter> <region>
#   e.g. s3://<bucket>/cluster-scripts/ http://<elb-hostname>/api /simflow/service-token eu-central-1
#
#   1. creates /shared/scripts and /shared/jobs (owner ec2-user)
#   2. copies the job scripts (*.sh, *.py) from S3 to /shared/scripts
#   3. reads the service token from SSM Parameter Store (<token_parameter>) and
#      writes it with the API URL to /shared/scripts/platform.env (chmod 600).
#      The job scripts (run_job.sh, report.sh) load that file with `source`.
#
# Safe to run twice: every step overwrites the same files.
# A non-zero exit makes ParallelCluster fail (and roll back) the cluster creation.

set -euo pipefail

if [ "$#" -ne 4 ]; then
  echo "usage: head_node_setup.sh <scripts_s3_uri> <api_url> <token_parameter> <region>" >&2
  exit 2
fi

SCRIPTS_S3_URI=$1
API_URL=$2
TOKEN_PARAM=$3
REGION=$4

SCRIPTS_DIR=${SCRIPTS_DIR:-/shared/scripts}
JOBS_DIR=${JOBS_DIR:-/shared/jobs}
OWNER=ec2-user

# 1. Folders
install -d -o "$OWNER" -g "$OWNER" -m 755 "$SCRIPTS_DIR" "$JOBS_DIR"

# 2. Scripts from S3 (only *.sh and *.py: a platform.env in S3 is never copied)
aws s3 cp --recursive --only-show-errors --region "$REGION" \
  --exclude "*" --include "*.sh" --include "*.py" \
  "$SCRIPTS_S3_URI" "$SCRIPTS_DIR/"
chown "$OWNER:$OWNER" "$SCRIPTS_DIR"/*
chmod 755 "$SCRIPTS_DIR"/*.sh

# 3. Token: SSM Parameter Store -> platform.env
#    The token is never printed; %q quotes values safely for `source`;
#    umask 077 makes the file 600 from the start; mv replaces it in one step.
TOKEN=$(aws ssm get-parameter --region "$REGION" --name "$TOKEN_PARAM" \
          --with-decryption --query Parameter.Value --output text)
umask 077
TMP=$(mktemp "$SCRIPTS_DIR/.platform.env.XXXXXX")
printf 'PLATFORM_API_URL=%q\nSERVICE_TOKEN=%q\n' "$API_URL" "$TOKEN" > "$TMP"
chown "$OWNER:$OWNER" "$TMP"
mv "$TMP" "$SCRIPTS_DIR/platform.env"
unset TOKEN

echo "head_node_setup: scripts in $SCRIPTS_DIR, job data in $JOBS_DIR, platform.env written"