#!/usr/bin/env bash
set -euo pipefail
umask 077
d=tmp/splab7
[[ ! -L tmp && ! -L $d ]]
mkdir -p "$d/db"
exec 9<"$d"
flock -n 9
key=$(sha256sum scripts/speaker_round7/*.py scripts/run_speaker_round7.sh tmp/splab4/split.json tmp/splab3/model/.complete asr/{pipeline,verification}.py scripts/speaker_round6/{run,scenes}.py | sha256sum)
if [[ -f "$d/key" ]]; then
    [[ $(cat "$d/key") == "$key" ]] || { echo "Incompatible round 7 cache" >&2; exit 1; }
else
    printf '%s\n' "$key" > "$d/key"
fi
[[ -s $d/start ]] || date +%s > "$d/start"
export AUDIO_INTEL_LOAD_ENV=0 AUDIO_INTEL_SPEAKER_VERIFICATION_V2=1 AUDIO_INTEL_DATA_DIR="$PWD/$d/db" AUDIO_INTEL_TEMP_DIR="$PWD/$d/temp"
export PYTHONPATH="$PWD/tmp/splab4/metrics:$PWD" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OPENBLAS_NUM_THREADS=1 NUMBA_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
unset OMP_THREAD_LIMIT
stage(){
    local left=$(( $(cat "$d/start")+7200-$(date +%s) ))
    ((left>0))
    timeout -k 5 "$left" nice -n 10 .runtime/asr/bin/python -Bu -m scripts.speaker_round7."$@"
}
for phase in dev held; do
    if [[ $phase == held && ! -s $d/winner ]]; then break; fi
    PYTHONPATH="$PWD/tmp/splab3/extra:$PWD" stage prepare "$phase" frames
    stage prepare "$phase" words
    workers=()
    for i in {0..4}; do
        stage evaluate "$phase" public "$i" >"$d/public$i.log" 2>&1 &
        workers+=("$!")
    done
    failed=0
    for pid in "${workers[@]}"; do wait "$pid" || failed=1; done
    ((failed==0))
    stage evaluate "$phase"
done
stage coverage
stage diagnose
stage report
du -sh "$d"
