#!/bin/bash
# run_job.sh — Slurm batch script; runs on a compute node. Queued by submit.sh:
#   sbatch --job-name=<job_id> --export=ALL,PKG_URI=...,PKG_SHA256=... run_job.sh
#
#   1. report RUNNING to the backend
#   2. download the model package from S3 and verify its SHA-256
#   3. run the (mock) solver
#   4. upload results and logs to s3://<bucket>/results/<job_id>/
#   5. report COMPLETED or FAILED — always, also after an error or a Slurm timeout
#
# Folders: scripts in $SCRIPTS_DIR (/shared/scripts), job data in $JOBS_DIR (/shared/jobs).
# Settings come from $PLATFORM_ENV (default /shared/scripts/platform.env, chmod 600).
# It is written when the cluster is provisioned and never committed:
#   PLATFORM_API_URL=http://<ingress-host>/api
#   SERVICE_TOKEN=<service token>
#   MOCK_SOLVER=/path/to/solver      (optional, default $SCRIPTS_DIR/mock_solver.sh)
#
# Safe to run twice (e.g. Slurm requeue): the backend treats a repeated event as a
# duplicate, and the upload overwrites the same S3 keys.

set -euo pipefail

# ── Inputs ─────────────────────────────────────────────────────────
: "${PKG_URI:?PKG_URI not set (passed by submit.sh)}"
: "${PKG_SHA256:?PKG_SHA256 not set (passed by submit.sh)}"
JOB_ID=${SLURM_JOB_NAME:?not running under Slurm}     # submit.sh sets --job-name=<job_id>
SLURM_ID=${SLURM_JOB_ID:?not running under Slurm}

# ── Folders on the cluster ─────────────────────────────────────────
SCRIPTS_DIR=${SCRIPTS_DIR:-/shared/scripts}   # all scripts + platform.env
JOBS_DIR=${JOBS_DIR:-/shared/jobs}            # job data, one folder per job
JOB_DATA_DIR=$JOBS_DIR/$JOB_ID                # this job (same folder submit.sh uses)
WORK_DIR=$JOB_DATA_DIR/run-$SLURM_ID          # this Slurm attempt
OUT_DIR=$WORK_DIR/output                      # everything in here is uploaded

# shellcheck source=/dev/null
source "${PLATFORM_ENV:-$SCRIPTS_DIR/platform.env}"
: "${PLATFORM_API_URL:?PLATFORM_API_URL not set in platform.env}"
: "${SERVICE_TOKEN:?SERVICE_TOKEN not set in platform.env}"

# Results go to the same bucket as the package: s3://<bucket>/models/... -> <bucket>
BUCKET=${PKG_URI#s3://}
BUCKET=${BUCKET%%/*}
RESULTS_URI="s3://$BUCKET/results/$JOB_ID/"

mkdir -p "$OUT_DIR"
cd "$WORK_DIR"

MOCK_SOLVER=${MOCK_SOLVER:-$SCRIPTS_DIR/mock_solver.sh}   # stands in for LS-DYNA
STAGE=start                              # named in the FAILED message

# ── On exit: hand over to finish.sh (upload results, report the outcome) ──
# Runs however the script ends: normal end, `exit`, an error under set -e, or
# SIGTERM (time limit or scancel), which the TERM trap turns into `exit 143`.
on_exit() {
  local rc=$?
  trap - EXIT TERM
  set +e
  "$SCRIPTS_DIR/finish.sh" "$rc" "$STAGE" "$OUT_DIR" "$RESULTS_URI" "$JOB_DATA_DIR/slurm-$SLURM_ID.out"
  exit $?                                # finish.sh exits with the job's final code
}
trap on_exit EXIT
trap 'echo "SIGTERM received (time limit or scancel)" >&2; STAGE="$STAGE, terminated"; exit 143' TERM

# ── Main ───────────────────────────────────────────────────────────
echo "job $JOB_ID, slurm $SLURM_ID, node $(hostname), package $PKG_URI"

"$SCRIPTS_DIR/report.sh" RUNNING "started on $(hostname)" || echo "warning: RUNNING was not recorded" >&2

STAGE=download
aws s3 cp --only-show-errors "$PKG_URI" "$WORK_DIR/model.zip"

STAGE=verify
EXPECTED_SHA256=$PKG_SHA256                                       # from the backend (MongoDB)
ACTUAL_SHA256=$(sha256sum "$WORK_DIR/model.zip" | cut -d' ' -f1)  # from the downloaded file

if [ "$ACTUAL_SHA256" != "$EXPECTED_SHA256" ]; then
  echo "SHA-256 mismatch for $PKG_URI" >&2
  echo "  expected: $EXPECTED_SHA256" >&2
  echo "  actual:   $ACTUAL_SHA256" >&2
  exit 3
fi

STAGE=unpack
rm -rf "$WORK_DIR/model"
python3 -m zipfile -e "$WORK_DIR/model.zip" "$WORK_DIR/model"   # unzip is not on every AMI

STAGE=solver
"$MOCK_SOLVER" "$WORK_DIR/model" "$OUT_DIR"

STAGE=done
