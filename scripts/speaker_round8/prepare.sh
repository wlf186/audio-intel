#!/usr/bin/env bash
set -euo pipefail
phase=$1
run(){ bash scripts/run_speaker_round8.sh "$@"; }
run data "$phase"
workers=()
for i in {0..3}; do
    run features "$phase" "$i" > "tmp/splab8/$phase.features$i.log" 2>&1 &
    workers+=("$!")
done
run neural "$phase"
for pid in "${workers[@]}"; do wait "$pid"; done
workers=()
for i in {0..3}; do
    run base "$phase" "$i" > "tmp/splab8/$phase.base$i.log" 2>&1 &
    workers+=("$!")
done
run decode "$phase" base
for pid in "${workers[@]}"; do wait "$pid"; done
run decode "$phase" real
