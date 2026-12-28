#!/bin/bash
# report.sh — send one job event to the backend: POST <api>/jobs/<job_id>/events
#   report.sh <status> [message] [exit_code]
#
# Runs inside a Slurm job: job_id comes from SLURM_JOB_NAME, the Slurm ID from
# SLURM_JOB_ID. API URL and token come from $PLATFORM_ENV
# (default: platform.env next to this script, /shared/scripts/platform.env).
# Retries network errors and 5xx. A 409 for RUNNING is retried too: the backend
# may not have recorded QUEUED yet.
# Exit 0 = event accepted, 1 = event not recorded, 2 = wrong usage.

set -euo pipefail

if (( $# < 1 || $# > 3 )); then
  echo "usage: report.sh <status> [message] [exit_code]" >&2
  exit 2
fi

STATUS=$1
MESSAGE=${2:-}
EXIT_CODE=${3:-}
JOB_ID=${SLURM_JOB_NAME:?not running under Slurm}
SLURM_ID=${SLURM_JOB_ID:?not running under Slurm}
SCRIPTS_DIR=$(dirname "$0")              # this script's folder: /shared/scripts
MAX_ATTEMPTS=5

# shellcheck source=/dev/null
source "${PLATFORM_ENV:-$SCRIPTS_DIR/platform.env}"
: "${PLATFORM_API_URL:?PLATFORM_API_URL not set in platform.env}"
: "${SERVICE_TOKEN:?SERVICE_TOKEN not set in platform.env}"

if ! BODY=$(python3 "$SCRIPTS_DIR/make_event.py" "$STATUS" "$SLURM_ID" "$MESSAGE" "$EXIT_CODE") \
    || [ -z "$BODY" ]; then
  echo "report $STATUS: failed to create event JSON" >&2
  exit 1
fi

for ((attempt = 1; attempt <= MAX_ATTEMPTS; attempt++)); do
  # Header from a file descriptor, so the token does not show up in `ps`
  code=$(curl -sS -o /dev/null -w '%{http_code}' --max-time 10 \
           -X POST "$PLATFORM_API_URL/jobs/$JOB_ID/events" \
           -H @<(printf 'Authorization: Bearer %s\n' "$SERVICE_TOKEN") \
           -H 'Content-Type: application/json' \
           -d "$BODY") || code=000

  case $code in
    2??)                                  # accepted
      exit 0 ;;
    409)                                  # transition rejected by the backend
      if [ "$STATUS" != RUNNING ]; then
        echo "report $STATUS: rejected by backend (409)" >&2
        exit 1
      fi ;;                               # RUNNING may come before QUEUED is recorded: retry
    4??)                                  # bad token, unknown job, invalid JSON: retry won't help
      echo "report $STATUS: HTTP $code, not retried" >&2
      exit 1 ;;
    *)                                    # 000 (no connection) or 5xx: temporary, retry
      ;;
  esac

  if ((attempt < MAX_ATTEMPTS)); then
    echo "report $STATUS: HTTP $code, retry $attempt of $((MAX_ATTEMPTS - 1))" >&2
    sleep $((attempt * 3))                # 3, 6, 9, 12 s
  fi
done

echo "report $STATUS: HTTP $code, giving up after $MAX_ATTEMPTS attempts" >&2
exit 1
