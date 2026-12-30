#!/usr/bin/env bash
set -euo pipefail
umask 077
run_large() { bash scripts/run_speaker_round8.sh large "$@"; }
run_large plan
for start in {0..30..3}; do
    complete=true
    for ((i=start; i<start+3 && i<31; i++)); do
        for mode in mix0 mix5 all0 clean; do
            for room in 0 1; do
                f=tmp/splab8/large-$i-$mode-$room
                if [[ ! -s $f.result || -f $f.wav ]]; then complete=false; fi
            done
        done
    done
    if [[ $complete == true ]]; then continue; fi
    run_large prepare "$start"
    for stage in features names; do
        workers=()
        for k in {0..3}; do
            run_large "$stage" "$start" "$k" >"tmp/splab8/large.$stage.$k.log" 2>&1 &
            workers+=("$!")
        done
        if [[ $stage == features ]]; then run_large frames "$start"; else run_large decode "$start"; fi
        for pid in "${workers[@]}"; do wait "$pid"; done
    done
    run_large score "$start"
    echo "completed $start"
done
run_large report
