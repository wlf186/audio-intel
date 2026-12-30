#!/usr/bin/env bash
# Linux offline lab. The previous rounds' public corpora and model caches are required.
set -euo pipefail
umask 077
run_round8() { bash scripts/run_speaker_round8.sh "$@"; }
for phase in dev one two; do
    run_round8 data "$phase"
    run_round8 validate "$phase" seal
    if [[ ! -s tmp/splab8/$phase.evaluation ]]; then
        bash scripts/speaker_round8/prepare.sh "$phase"
        workers=()
        for i in {0..4}; do
            run_round8 names "$phase" "$i" check V N >"tmp/splab8/$phase.names$i.log" 2>&1 &
            workers+=("$!")
        done
        run_round8 recover "$phase"
        for pid in "${workers[@]}"; do wait "$pid"; done
    fi
    run_round8 validate "$phase"
    run_round8 space "$phase"
done
run_round8 recovery real dev one two
run_round8 recovery regression dev one two
bash scripts/run_speaker_real50.sh
bash scripts/check_speaker_followup.sh
run_round8 aliases
bash scripts/run_speaker_large.sh
run_round8 summary
run_round8 audit
