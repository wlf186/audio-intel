#!/usr/bin/env bash
set -euo pipefail
umask 077
d=tmp/splab10
[[ ! -L tmp && ! -L $d ]]
mkdir -p "$d/db"
[[ -s $d/start ]] || date +%s >"$d/start"
left=$(( $(cat "$d/start")+14400-$(date +%s) ))
((left>0)) || exit 124
(( $(du -sk "$d" | cut -f1) < 655360 )) || exit 1
export AUDIO_INTEL_LOAD_ENV=0 AUDIO_INTEL_SPEAKER_VERIFICATION_V2=1 AUDIO_INTEL_DATA_DIR="$PWD/$d/db" AUDIO_INTEL_TEMP_DIR="$PWD/$d/temp"
export PYTHONPATH="$PWD/tmp/splab4/metrics:$PWD" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
export OPENBLAS_NUM_THREADS=1 NUMBA_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
case "${1:-}" in
    private|review|sensitivity|controls|audit|cost|accept)
        module="${1}_round10"
        shift
        ;;
    *) module=speaker_round10 ;;
esac
exec timeout -k 5 "$left" nice -n 10 .runtime/asr/bin/python -Bu -m "scripts.$module" "$@"
