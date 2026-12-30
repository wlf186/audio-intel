#!/usr/bin/env bash
# Linux GPU lab. The two job IDs must refer to the same local PCM and enhancement.
set -euo pipefail
umask 077
d=tmp/splab5
[[ -f scripts/speaker_round5/run.py && ! -L tmp && ! -L "$d" && ! -L "$d/start" ]]
mkdir -p "$d"
exec 9<"$d"
flock -n 9
if [[ ${1:-} == cleanup ]]; then
    [[ -f "$d/start" ]]
    first=$(cat "$d/start")
    [[ "$first" =~ ^[0-9]+$ ]]
    (( $(date +%s) - first >= 604800 ))
    rm -rf -- "$d"
    exit
fi
[[ $# == 4 && "$1" =~ ^https?://(127\.0\.0\.1|localhost):[0-9]+$ && -f "$2" ]]
[[ "$3" =~ ^[0-9a-f]{32}$ && "$4" =~ ^[0-9a-f]{32}$ && -s tmp/splab4/report.json ]]
[[ -f "$d/start" ]] || date +%s >"$d/start"
first=$(cat "$d/start")
[[ "$first" =~ ^[0-9]+$ ]]
export AUDIO_INTEL_LOAD_ENV=0 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD"
export AUDIO_INTEL_DATA_DIR="$PWD/$d/db" AUDIO_INTEL_TEMP_DIR="$PWD/$d/temp"
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=2 OMP_NUM_THREADS=2 NUMBA_NUM_THREADS=2
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
py=.runtime/asr/bin/python
key=$( { sha256sum scripts/speaker_round5/*.py tmp/splab4/freeze.json; printf '%s\n' "$@"; } | sha256sum )
if [[ -f "$d/key" ]]; then
    [[ "$key" == "$(cat "$d/key")" ]] || { echo 'Experiment changed. Use a fresh lab directory.' >&2; exit 1; }
elif [[ -e "$d/report.json" ]]; then
    echo 'Existing manual experiment. Retain its reports and use a fresh directory.' >&2
    exit 1
else
    echo "$key" >"$d/key"
fi
stage() {
    local label=$1 sub=$2 left=$((first+7200-$(date +%s)))
    shift 2
    ((left > 0)) || return 1
    timeout -k 10 "$left" "$py" -u -m "scripts.speaker_round5.$sub" "$@" >"$d/$label.log" 2>&1 || {
        tail -c 800 "$d/$label.log" >&2
        return 1
    }
}
pids=()
for i in 0 1 2 3 4; do
    stage "run$i" run "$i" 5 &
    pids+=("$!")
done
failed=0
for pid in "${pids[@]}"; do wait "$pid" || failed=1; done
((failed==0))
for i in 706 707 708 709 710; do
    [[ -f "$d/native$i.json" ]] || stage "private$i" private "$i" "$@"
done
PYTHONPATH="$PWD/tmp/splab4/metrics:$PWD" stage score report public
stage trace diagnose
AUDIO_INTEL_SPEAKER_VERIFICATION_V2=1 stage timing benchmark
stage report report final
cat "$d/report.log"
