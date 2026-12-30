#!/usr/bin/env bash
set -euo pipefail
umask 077
d=tmp/splab8
[[ ! -L tmp && ! -L $d ]]
mkdir -p "$d/db"
[[ -s $d/start ]] || date +%s > "$d/start"
start=$(cat "$d/start")
[[ $start =~ ^[0-9]+$ ]]
left=$((start+14400-$(date +%s)))
((left>0)) || { echo "Lab budget exhausted" >&2; exit 124; }
# Leave headroom for temporary ASR work, which is removed on stage exit.
(( $(du -sk "$d" | cut -f1) < 655360 )) || { echo "Lab storage limit" >&2; exit 1; }
export AUDIO_INTEL_LOAD_ENV=0 AUDIO_INTEL_SPEAKER_VERIFICATION_V2=1
export AUDIO_INTEL_DATA_DIR="$PWD/$d/db" AUDIO_INTEL_TEMP_DIR="$PWD/$d/temp"
export PYTHONPATH="$PWD/tmp/splab4/metrics:$PWD" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
export OPENBLAS_NUM_THREADS=1 NUMBA_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
unset OMP_THREAD_LIMIT
if [[ $1 == neural || ${2:-} == frames || ${2:-} == rescan || ${3:-} == frames ]]; then
    export PYTHONPATH="$PWD/tmp/splab3/extra:$PWD"
fi
case "$1" in
    audit) module=audit_speaker_round8 ;;
    large) module=check_speaker_large ;;
    aliases) module=check_speaker_identity ;;
    cost) module=benchmark_speaker_round8 ;;
    warm) module=benchmark_speaker_warm ;;
    cohort) module=check_speaker_real50 ;;
    summary) module=speaker_round8_result ;;
    recovery) shift; module="speaker_recovery.$1" ;;
    *) module="speaker_round8.$1" ;;
esac
shift
exec timeout -k 5 "$left" nice -n 10 .runtime/asr/bin/python -Bu -m "scripts.$module" "$@"
