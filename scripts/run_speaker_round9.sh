#!/usr/bin/env bash
set -euo pipefail
umask 077
d=tmp/splab9
[[ ! -L tmp && ! -L $d ]]
mkdir -p "$d/db"
[[ -s $d/start ]] || date +%s >"$d/start"
left=$(( $(cat "$d/start")+14400-$(date +%s) ))
((left>0)) || exit 124
(( $(du -sk "$d" | cut -f1) < 655360 )) || exit 1
export AUDIO_INTEL_LOAD_ENV=0 AUDIO_INTEL_SPEAKER_VERIFICATION_V2=1 AUDIO_INTEL_DATA_DIR="$PWD/$d/db" AUDIO_INTEL_TEMP_DIR="$PWD/$d/temp"
export PYTHONPATH="$PWD/tmp/splab4/metrics:$PWD" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
export OPENBLAS_NUM_THREADS=1 NUMBA_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
if [[ $1 == audit ]]; then module=audit_speaker_round8; shift
elif [[ $1 == score ]]; then module=score_round9; shift
elif [[ $1 == anchor ]]; then module=round9_anchor; shift
elif [[ $1 == repeat ]]; then module=verify_speaker_round9; shift
elif [[ $1 == controls ]]; then module=control_speaker_round9; shift
elif [[ $1 == routes ]]; then module=route_speaker_round9; shift
elif [[ $1 == cleanup || $1 == summary ]]; then module=report_speaker_round9
elif [[ $1 == diagnose ]]; then module=diagnose_speaker_round9; shift
elif [[ $1 == hot ]]; then module=benchmark_speaker9_hot; shift
elif [[ $1 == check ]]; then module=audit_speaker_round9; shift
elif [[ $1 == cost ]]; then module=benchmark_round9; shift
elif [[ $1 == negatives ]]; then module=round9_negative; shift
elif [[ $1 == final ]]; then module=round9_final; shift
elif [[ $1 == group ]]; then module=round9_group; shift
elif [[ $1 == fresh ]]; then module=round9_fresh; shift
elif [[ $1 == compare ]]; then module=round9_compare; shift
elif [[ $1 == context ]]; then module=context_speaker_round9; shift
elif [[ $1 == utterance ]]; then module=utterance_speaker_round9; shift
elif [[ $1 == confirm ]]; then module=confirm_speaker_round9; shift
elif [[ $1 == full ]]; then module=cost_limited_speaker_round9; shift
elif [[ $1 == private ]]; then module=private_speaker_round9; shift
elif [[ $1 == acceptance ]]; then module=result_limited_speaker_round9; shift
elif [[ $1 == limited ]]; then module=limited_speaker_round9; shift
elif [[ $1 == scaled ]]; then module=multiscale_speaker_round9; shift
elif [[ $1 == bridge ]]; then module=bridge_speaker_round9; shift
elif [[ $1 == refresh ]]; then module=refresh_speaker_round9; shift
elif [[ $1 == review ]]; then module=round9_review; shift
elif [[ $1 == prepare-large ]]; then module=round9_large; shift
else module=speaker_round9; fi
exec timeout -k 5 "$left" nice -n 10 .runtime/asr/bin/python -Bu -m "scripts.$module" "$@"
