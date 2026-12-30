#!/usr/bin/env bash
set -euo pipefail
umask 077
workers=()
for k in {0..3}; do
    bash scripts/run_speaker_round8.sh cohort "$k" >"tmp/splab8/real50.$k.log" 2>&1 &
    workers+=("$!")
done
bash scripts/run_speaker_round8.sh cohort decode >tmp/splab8/real50.decode.log 2>&1
for pid in "${workers[@]}"; do wait "$pid"; done
bash scripts/run_speaker_round8.sh cohort report
