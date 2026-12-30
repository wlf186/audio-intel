#!/usr/bin/env bash
# From repository root. One experiment per checkout. See docs/SPEAKER_LAB.md.
set -euo pipefail
[[ -f scripts/speaker_lab/search.py && -x .runtime/api/bin/python ]] || exit 1
lab="$PWD/tmp/splab"
[[ ! -L "$lab" ]] || exit 1
export PYTHONPATH="$PWD" AUDIO_INTEL_LOAD_ENV=0 AUDIO_INTEL_DATA_DIR="$lab/db" AUDIO_INTEL_TEMP_DIR="$lab/temp"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=2 OMP_NUM_THREADS=3 NUMBA_NUM_THREADS=2
if [[ "${1:-}" == 'cleanup' ]]; then
    if [[ -e "$lab/start" ]] && (( $(date +%s) - $(cat "$lab/start") >= 604800 )); then
        rm -rf -- "$lab"
    fi
    exit 0
fi
mkdir -p "$lab"
if [[ -f "$lab/frozen.json" && -f "$lab/report.json" ]] &&
   .runtime/api/bin/python -B - <<'PYTHON'
import json
from pathlib import Path
import sys

root = Path('tmp/splab')
report = json.loads((root/'report.json').read_text(encoding='utf8'))
frozen = json.loads((root/'frozen.json').read_text(encoding='utf8'))
audit_missing = frozen['config'][-2:] == ['raw', 'robust'] and not (root/'audit.json').exists()
sys.exit('stability' not in report or audit_missing)
PYTHON
then
    exec .runtime/api/bin/python -B scripts/report_speaker_lab.py
fi
if [[ ! -f "$lab/start" ]]; then date +%s >"$lab/start"; fi
remaining=$((21600 + $(cat "$lab/start") - $(date +%s)))
if (( remaining <= 0 )); then echo 'Six-hour run window has expired' >&2; exit 1; fi
stage() {
    local name="$1"
    shift
    local seconds=$((21600 + $(cat "$lab/start") - $(date +%s)))
    ((seconds > 0)) || exit 1
    echo "Starting $name"
    timeout -k 20 "$seconds" "$@" >"$lab/$name.log" 2>&1 || { tail -c 1200 "$lab/$name.log" >&2; exit 1; }
}
asr=.runtime/asr/bin/python
stage fetch bash scripts/speaker_lab/fetch.sh
if ! .runtime/api/bin/python -B - <<'PYTHON'
from pathlib import Path
import sys
root = Path('tmp/splab')
sys.exit(not all((root/f'v{i}_{j}.wav').is_file()
                 for i in range(48) for j in range(100 if i % 24 < 8 else 7)))
PYTHON
then
    stage voices .runtime/tts/bin/python -Bu -m scripts.speaker_lab.voices
fi
for group in dev val public; do
    stage "$group" "$asr" -Bu -m scripts.speaker_lab.stage "$group"
done
if [[ ! -f "$lab/frozen.json" ]]; then
    stage screen "$asr" -Bu -m scripts.speaker_lab.search screen
    stage refine "$asr" -Bu -m scripts.speaker_lab.refine
fi
stage noise "$asr" -Bu -m scripts.speaker_lab_noise
stage blind "$asr" -Bu -m scripts.speaker_lab.search blind
stage audit "$asr" -Bu -m scripts.audit_speaker_lab
.runtime/api/bin/python -B scripts/report_speaker_lab.py
