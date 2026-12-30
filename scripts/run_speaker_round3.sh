#!/usr/bin/env bash
# Linux GPU only, from repository root. No deployment file is read or changed.
set -euo pipefail
umask 077
work="$PWD/tmp/splab3"
[[ -f scripts/speaker_round3/trial.py && ! -L tmp && ! -L "$work" ]] || exit 1
[[ $# == 0 || ( $# == 1 && "$1" == cleanup && -f "$work/start" ) ]] || exit 1
[[ ! -L "$work/start" ]] || exit 1
mkdir -p "$work"
exec 9<"$work"
flock -n 9 || exit 1
if [[ ! -f "$work/start" ]]; then date +%s >"$work/start"; fi
first=$(cat "$work/start")
[[ "$first" =~ ^[0-9]+$ ]] || exit 1
if [[ "${1:-}" == cleanup ]]; then
    (( $(date +%s) - first >= 604800 )) || exit 1
    rm -rf -- "$work"
    exit 0
fi
[[ -e tmp/splab2/freeze.json && -e tmp/splab/report.json ]] || exit 1
export PYTHONDONTWRITEBYTECODE=1 AUDIO_INTEL_LOAD_ENV=0 AUDIO_INTEL_DATA_DIR="$work/db" AUDIO_INTEL_TEMP_DIR="$work/temp"
export PYTHONPATH="$PWD" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=2 OMP_NUM_THREADS=3 NUMBA_NUM_THREADS=2
asr=.runtime/asr/bin/python
if [[ -e "$work/report.json" ]]; then exec "$asr" scripts/report_speaker_round3.py; fi

stop_runs() {
    local pids
    pids=$(jobs -pr)
    if [[ -n "$pids" ]]; then kill $pids 2>/dev/null || true; wait || true; fi
}
trap stop_runs EXIT
trap 'exit 130' INT TERM
start_run() {
    local label=$1 left=$((14400 + first - $(date +%s)))
    shift
    ((left>0)) || exit 1
    timeout -k 10 "$left" "$@" >"$work/$label.log" 2>&1 &
    pid=$!
}
stage() {
    start_run "$@"
    wait "$pid" || { tail -c 1400 "$work/$1.log" >&2; exit 1; }
}
shards() {
    local sub=$1 prefix=$2 i
    local -a pids=()
    for i in 0 1 2; do
        start_run "$sub$prefix$i" "$asr" -u -m scripts.speaker_round3."$sub" "$prefix" "$i" 3
        pids+=("$pid")
    done
    for i in "${pids[@]}"; do wait "$i"; done
}
if [[ ! -f "$work/archive.ready" ]]; then
    start_run ali "$asr" -m scripts.speaker_round3.archive
    archive_pid=$pid
fi
if [[ ! -f "$work/notsofar.json" ]]; then stage ns "$asr" -m scripts.speaker_round3.fetch ns; fi
stage model "$asr" -m scripts.speaker_round3.fetch model
if [[ ! -d "$work/extra/transformers" ]]; then
    stage install .runtime/bin/uv pip install --target "$work/extra" --python "$asr" transformers==5.27.1
fi
if [[ ! -f "$work/freeze.json" ]]; then
    PYTHONPATH="$work/extra:$PWD" stage devgpu "$asr" -m scripts.speaker_round3.neural $(ls tmp/splab2/*.truth.json | sed 's/truth.json/wav/')
    stage train "$asr" -m scripts.speaker_round3.train
    stage freeze "$asr" -m scripts.speaker_round3.trial freeze
fi
if [[ $(find "$work" -maxdepth 1 -name "MTG*.truth.json" | wc -l) != 37 ]]; then stage us "$asr" -m scripts.speaker_round3.data ns; fi
if [[ -n "${archive_pid:-}" ]]; then wait "$archive_pid"; fi
if [[ $(find "$work" -maxdepth 1 -name "mix*.truth.json" | wc -l) != 12 ]]; then stage stage "$asr" -m scripts.speaker_round3.data ali; fi
for prefix in MTG R mix;do
    sources=()
    for f in "$work"/"$prefix"*.truth.json; do sources+=("${f%.truth.json}.wav"); done
    PYTHONPATH="$work/extra:$PWD" stage "frames$prefix" "$asr" -m scripts.speaker_round3.neural "${sources[@]}"
    shards data "$prefix"
    shards trial "$prefix"
done
stage repeats "$asr" -u scripts/repeat_speaker_round3.py
AUDIO_INTEL_SPEAKER_VERIFICATION_V2=1 stage timing "$asr" -u scripts/benchmark_speaker_round3.py MTG_32100 R8002_M8002
stage report "$asr" scripts/report_speaker_round3.py
