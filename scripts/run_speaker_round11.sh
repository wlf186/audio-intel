#!/usr/bin/env bash
set -euo pipefail
umask 077
d=tmp/splab11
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
    corroborate) module=corroborate_round11; shift ;;
    split) module=split_round11; shift ;;
    witness) module=witness_round11; shift ;;
    private) module=private_round11; shift ;;
    timing) module=replay_round11; shift
        for kind in "$@"; do [[ $kind == long || $kind == quiet ]] || exit 2; done
        [[ $# -gt 0 ]] || set -- long quiet ;;
    device) module=device_round11; shift
        [[ $# == 1 && $1 =~ ^(dev|one|two)$ ]] || exit 2 ;;
    "") module=accept_round11 ;;
    *) exit 2 ;;
esac
exec timeout -k 5 "$left" nice -n 10 .runtime/asr/bin/python -Bu -m "scripts.$module" "$@"
