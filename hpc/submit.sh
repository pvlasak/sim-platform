#!/bin/bash
# submit.sh — runs on the HPC head node, started by the backend through SSM:
#   sudo -u ec2-user /shared/scripts/submit.sh <job_id> <package_s3_uri> <package_sha256> <nodes> <max_runtime_minutes>
#
# Puts run_job.sh into the Slurm queue.
# stdout: ONLY the Slurm job ID (the backend stores it as slurm_job_id).
# stderr: messages for humans (the backend shows them when submission fails).
# Safe to run twice: a second call for the same job_id does not submit again.

set -euo pipefail
export PATH=/opt/slurm/bin:$PATH          # sbatch is not on PATH for non-login shells

if [ "$#" -ne 5 ]; then
  echo "usage: submit.sh <job_id> <package_s3_uri> <package_sha256> <nodes> <max_runtime_minutes>" >&2
  exit 2
fi

JOB_ID=$1
PKG_URI=$2
PKG_SHA256=$3
NODES=$4
MAX_MIN=$5

SCRIPTS_DIR=$(dirname "$0")                   # this script's folder: /shared/scripts
JOBS_DIR=/shared/jobs                         # job data, one folder per job
JOB_DATA_DIR=$JOBS_DIR/$JOB_ID
MARKER=$JOB_DATA_DIR/.submitted                # holds the Slurm job ID once submitted
mkdir -p "$JOB_DATA_DIR"

# Already submitted? Print the same Slurm job ID again and stop.
if [ -s "$MARKER" ]; then
  cat "$MARKER"
  exit 0
fi

# Create a file only if it does not exist yet. The check and the create are
# one atomic step, so when two calls race, exactly one of them succeeds.
create_if_absent() {
  ( set -o noclobber; : > "$1" ) 2>/dev/null
}

# Claim the job, so two parallel calls cannot both submit
if ! create_if_absent "$MARKER"; then
  echo "submission for $JOB_ID already in progress" >&2
  exit 1
fi

# Submit. --parsable makes sbatch print only the job ID (e.g. "42")
if ! SLURM_ID=$(sbatch --parsable \
      --job-name="$JOB_ID" \
      --nodes="$NODES" \
      --time="$MAX_MIN" \
      --output="$JOB_DATA_DIR/slurm-%j.out" \
      --export=ALL,PKG_URI="$PKG_URI",PKG_SHA256="$PKG_SHA256" \
      "$SCRIPTS_DIR/run_job.sh"); then
  rm -f "$MARKER"                         # release the claim so a retry can submit
  echo "sbatch failed for $JOB_ID" >&2
  exit 1
fi

echo "$SLURM_ID" > "$MARKER"
echo "$SLURM_ID"