#!/usr/bin/env bash
# Single-host reproduction. Uses the first lab as a read-only source.
set -euo pipefail
umask 077
lab="$PWD/tmp/splab2"
[[ -f scripts/speaker_round2/trial.py && ! -L tmp && ! -L "$lab" ]] || exit 1
if [[ "${1:-}" == cleanup ]]; then
    [[ -f "$lab/start" && ! -L "$lab/start" ]] || exit 1
    exec 9<"$lab"
    flock -n 9 || exit 1
    first=$(cat "$lab/start")
    [[ "$first" =~ ^[0-9]+$ ]] && (( $(date +%s) - first >= 604800 )) || exit 1
    rm -rf -- "$lab"
    exit 0
fi
[[ $# == 0 && -f tmp/splab/report.json ]] || exit 1
mkdir -p "$lab"
export PYTHONPATH="$PWD" AUDIO_INTEL_LOAD_ENV=0 AUDIO_INTEL_DATA_DIR="$lab/db" AUDIO_INTEL_TEMP_DIR="$lab/temp"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=2 OMP_NUM_THREADS=3 NUMBA_NUM_THREADS=2
asr=.runtime/asr/bin/python
exec 9<"$lab"
flock -n 9 || exit 1
if [[ ! -f "$lab/start" ]]; then date +%s >"$lab/start"; fi
stop_stages() {
    local running
    running=$(jobs -pr)
    if [[ -n "$running" ]]; then
        kill $running 2>/dev/null || true
        wait || true
    fi
}
trap stop_stages EXIT
trap 'exit 130' INT TERM
start_stage() {
    local label="$1"
    shift
    local left=$((7200+$(cat "$lab/start")-$(date +%s)))
    ((left>0)) || exit 1
    timeout -k 10 "$left" "$asr" -Bu "$@" >"$lab/$label.log" 2>&1 &
    worker=$!
}
stage() {
    start_stage "$@"
    wait "$worker" || { tail -c 1000 "$lab/$1.log" >&2; exit 1; }
}
if [[ ! -f "$lab/controls.json" ]]; then
    start_stage get -m scripts.speaker_round2.fetch
    fetchpid=$worker
    while [[ ! -s "$lab/test.tar.gz" || ! -f "$lab/.complete" ]]; do
        kill -0 "$fetchpid" 2>/dev/null || wait "$fetchpid"
        sleep 2
    done
    start_stage stage -m scripts.speaker_round2.data stage
    unpackpid=$worker
    start_stage prepare -m scripts.speaker_round2.data prepare
    preppid=$worker
    start_stage stream -m scripts.speaker_round2.stream
    streampid=$worker
    if [[ ! -f "$lab/freeze.json" ]]; then
        stage noise -m scripts.speaker_round2.noise
        for i in 0 1 2 3; do
            start_stage "dev$i" -m scripts.speaker_round2.acoustics dev "$i" 4
            pids[i]=$worker
        done
        for pid in "${pids[@]}"; do wait "$pid"; done
        stage train -m scripts.speaker_round2.score
        stage freeze -m scripts.speaker_round2.trial freeze
    fi
    start_stage controls -m scripts.speaker_round2.controls
    ctlpid=$worker
    for pid in "$fetchpid" "$unpackpid" "$preppid" "$streampid" "$ctlpid"; do wait "$pid"; done
    stage finalize -m scripts.speaker_round2.finalize
fi
if [[ ! -f "$lab/timing0.json" || ! -f "$lab/timing1.json" || ! -f "$lab/timing2.json" || ! -f "$lab/timing3.json" ]]; then
    AUDIO_INTEL_SPEAKER_VERIFICATION_V2=1 stage timing scripts/benchmark_speaker_trial.py
fi
if [[ ! -f "$lab/short.json" ]]; then stage short scripts/short_speaker_trial.py; fi
.runtime/api/bin/python -B scripts/report_speaker_round2.py
