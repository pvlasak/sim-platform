#!/bin/bash
# finish.sh — last stage of a job: upload results and logs, then report the outcome.
#   finish.sh <exit_code> <stage> <out_dir> <results_uri> <slurm_log>
#
# Called from run_job.sh's EXIT trap, so it runs however the job ended.
# Exits with the job's final exit code (a failed upload turns 0 into an error).
# Must stay quick: after SIGTERM, Slurm kills the job KillWait seconds later
# (default 30).

set -uo pipefail                         # no -e: do every step even if one fails

if [ "$#" -ne 5 ]; then
  echo "usage: finish.sh <exit_code> <stage> <out_dir> <results_uri> <slurm_log>" >&2
  exit 2
fi

RC=$1
STAGE=$2
OUT_DIR=$3
RESULTS_URI=$4
SLURM_LOG=$5
SCRIPTS_DIR=$(dirname "$0")              # this script's folder: /shared/scripts

# Upload whatever exists, also after a failure
aws s3 cp --recursive --only-show-errors "$OUT_DIR/" "$RESULTS_URI"
UPLOAD_RC=$?
aws s3 cp --only-show-errors "$SLURM_LOG" "${RESULTS_URI}logs/$(basename "$SLURM_LOG")"

if [ "$RC" -eq 0 ] && [ "$UPLOAD_RC" -ne 0 ]; then
  RC=$UPLOAD_RC
  STAGE=upload
fi

if [ "$RC" -eq 0 ]; then
  "$SCRIPTS_DIR/report.sh" COMPLETED "solver finished normally; results in $RESULTS_URI" 0
else
  "$SCRIPTS_DIR/report.sh" FAILED "failed in stage '$STAGE' (exit $RC); logs in ${RESULTS_URI}logs/" "$RC"
fi

exit "$RC"
