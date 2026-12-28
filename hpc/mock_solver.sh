#!/bin/bash
# mock_solver.sh — stands in for LS-DYNA (no licence in this proof of concept).
#   mock_solver.sh <model_dir> <out_dir>
#
# Needs exactly one *.key file in <model_dir>. Writes d3hsp, glstat and small
# d3plot files to <out_dir>. Exit 0 = normal termination.
# MOCK_STEPS (default 5) and MOCK_STEP_SECONDS (default 10) set the run length.

set -euo pipefail

if [ "$#" -ne 2 ]; then
  echo "usage: mock_solver.sh <model_dir> <out_dir>" >&2
  exit 2
fi

MODEL_DIR=$1
OUT_DIR=$2
STEPS=${MOCK_STEPS:-5}
STEP_SECONDS=${MOCK_STEP_SECONDS:-10}

# Exactly one main keyword file
KEY_COUNT=$(find "$MODEL_DIR" -type f -name '*.key' | wc -l)
if [ "$KEY_COUNT" -ne 1 ]; then
  echo "expected exactly one *.key file in $MODEL_DIR, found $KEY_COUNT" >&2
  exit 4
fi
KEY_FILE=$(find "$MODEL_DIR" -type f -name '*.key')
KEY_NAME=$(basename "$KEY_FILE")

mkdir -p "$OUT_DIR"
echo "mock LS-DYNA: input $KEY_NAME, $STEPS steps"

# d3hsp: run log
{
  echo " LS-DYNA (mock solver, SIM proof of concept)"
  echo " job id     : ${SLURM_JOB_NAME:-unknown}"
  echo " input file : $KEY_NAME"
  echo " host       : $(hostname)"
  echo " started    : $(date -u +%FT%TZ)"
  echo
} > "$OUT_DIR/d3hsp"

# glstat: global energies, one line per step
echo "cycle time kinetic_energy internal_energy" > "$OUT_DIR/glstat"

for ((step = 1; step <= STEPS; step++)); do
  sleep "$STEP_SECONDS"

  cycle=$((step * 1000))
  time="$step.0e-03"                            # 1 ms per step
  kinetic=$((1000 * (STEPS - step) / STEPS))    # kinetic energy turns into
  internal=$((1000 - kinetic))                  # internal energy, total 1000

  echo "$cycle $time $kinetic $internal" >> "$OUT_DIR/glstat"
  echo " cycle $cycle  t = $time  write d3plot state $step" >> "$OUT_DIR/d3hsp"
  echo "  step $step/$STEPS: t = $time"

  head -c 64K /dev/urandom > "$OUT_DIR/d3plot$(printf '%02d' "$step")"
done

echo " N o r m a l    t e r m i n a t i o n" | tee -a "$OUT_DIR/d3hsp"
