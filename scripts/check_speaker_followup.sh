#!/usr/bin/env bash
set -euo pipefail
umask 077
run_followup() { bash scripts/run_speaker_round8.sh recovery followup "$@"; }
if [[ -s tmp/splab8/extra.results ]]; then
    bash scripts/run_speaker_round8.sh audit followup
    run_followup evaluate
    exit 0
fi
run_followup prepare
for stage in features names; do
    workers=()
    for k in {0..3}; do
        run_followup "$stage" "$k" >"tmp/splab8/extra.$stage.$k.log" 2>&1 &
        workers+=("$!")
    done
    if [[ $stage == features ]]; then run_followup frames; else run_followup decode; fi
    for pid in "${workers[@]}"; do wait "$pid"; done
done
run_followup evaluate
