#!/usr/bin/env bash
# Isolated Linux GPU experiment. Run from the project root.
set -euo pipefail
umask 077
d=tmp/splab6
[[ -f scripts/speaker_round6/scenes.py && ! -L tmp && ! -L "$d" && ! -L "$d/start" ]]
mkdir -p "$d"/{db,listen}
if [[ ${1:-} == all ]]; then
    [[ $# == 5 && "$2" =~ ^https?://(127\.0\.0\.1|localhost):[0-9]+$ ]]
    [[ "$4" =~ ^[0-9a-f]{32}$ && "$5" =~ ^[0-9a-f]{32}$ ]]
    [[ -s tmp/splab4/split.json && -s tmp/splab2/freeze.json && -s tmp/splab/v47_4.wav ]]
    exec 9<"$d"
    flock -n 9
    key=$( { sha256sum scripts/speaker_round6/*.py tmp/splab{2,4}/freeze.json; printf '%s\n' "$@"; } | sha256sum )
    if [[ -s "$d/key" ]]; then
        [[ "$key" == "$(cat "$d/key")" ]] || exit 1
    elif [[ -e "$d/start" ]]; then
        echo 'Keep the existing manual run separate. Use a fresh workspace.' >&2
        exit 1
    else
        echo "$key" >"$d/key"
    fi
    shift
    stage() {
        local log=$1
        shift
        bash scripts/run_speaker_round6.sh "$@" >"$d/$log.log" 2>&1 || {
            tail -c 600 "$d/$log.log" >&2
            return 1
        }
    }
    stages() {
        local name=$1 count=$2 failed=0 i pid
        local pids=()
        for ((i=0; i<count; i++)); do
            if [[ "$name" == public || "$name" == rescue ]]; then
                stage "$name$i" "$name" "$i" "$count" &
            else
                stage "$name$i" "$name" "$i" &
            fi
            pids+=("$!")
        done
        for pid in "${pids[@]}"; do wait "$pid" || failed=1; done
        ((failed == 0))
    }
    test -s "$d/start" || date +%s >"$d/start"
    stages scenes 6
    stages run 6
    for name in pairs negative swap local bands rooms; do stage "$name" "$name"; done
    stage original rescue private "$@"
    stages public 8
    stages rescue 8
    stage results results simulation private public
    stage timing timing
    mkdir -p "$d/share"
    for name in contrast listen publish; do stage "$name" "$name" "$d/share"; done
    exit 0
fi
[[ $# -gt 0 ]]
test -s "$d/start" || date +%s >"$d/start"
export AUDIO_INTEL_LOAD_ENV=0 AUDIO_INTEL_SPEAKER_VERIFICATION_V2=1 AUDIO_INTEL_DATA_DIR="$PWD/$d/db" AUDIO_INTEL_TEMP_DIR="$PWD/$d/temp"
export PYTHONPATH="$PWD/tmp/splab4/metrics:$PWD" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OPENBLAS_NUM_THREADS=1 NUMBA_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
unset OMP_THREAD_LIMIT
if [[ "$1" != timing ]]; then export GOMP_SPINCOUNT=0; fi
left=$(( $(cat "$d/start")+7200-$(date +%s) ))
((left>0))
exec timeout -k 8 "$left" nice -n 10 .runtime/asr/bin/python -Bu -m scripts.speaker_round6."$@"
