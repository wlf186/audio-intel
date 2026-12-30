#!/usr/bin/env bash
# Linux GPU lab only. Reuse the first three rounds, including their pinned models.
set -euo pipefail
umask 077
d=tmp/splab4
py=.runtime/asr/bin/python
[[ -f scripts/speaker_round4/trial.py && ! -L tmp && ! -L "$d" && ! -L "$d/start" ]]
mkdir -p "$d"
exec 9<"$d"
flock -n 9
if [[ ! -f "$d/start" ]]; then date +%s >"$d/start"; fi
first=$(cat "$d/start")
[[ "$first" =~ ^[0-9]+$ ]]
if [[ ${1:-} == cleanup ]]; then
    (( $(date +%s) - first >= 604800 ))
    rm -rf -- "$d"
    exit
fi
export AUDIO_INTEL_LOAD_ENV=0 AUDIO_INTEL_DATA_DIR="$PWD/$d/db" AUDIO_INTEL_TEMP_DIR="$PWD/$d/temp"
export PYTHONPATH="$PWD" PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=2 OMP_NUM_THREADS=3 NUMBA_NUM_THREADS=2
if [[ -f "$d/report.json" ]]; then
    exec "$py" -c 'from scripts.report_speaker_round4 import *
Path("logs").mkdir(exist_ok=True)
Path("logs/speaker-round4.html").write_text(render(load(ROOT/"report.json")), encoding="utf8")'
fi
[[ -f tmp/splab3/notsofar.json && -f tmp/splab2/test.tar.gz && -f tmp/splab/report.json ]]
[[ $# == 3 && "$1" =~ ^https?://(127\.0\.0\.1|localhost):[0-9]+$ && "$2" =~ ^[0-9a-f]{32}$ && "$3" =~ ^[0-9a-f]{32}$ ]]
run_step() {
    local label=$1 left=$((first + 14400 - $(date +%s)))
    shift
    (( left > 0 ))
    timeout -k 10 "$left" "$@" >"$d/$label.log" 2>&1 || {
        tail -c 1000 "$d/$label.log" >&2
        return 1
    }
}
module() {
    local label=$1 sub=$2
    shift 2
    run_step "$label" "$py" -u -m "scripts.speaker_round4.$sub" "$@"
}
download() {
    local target=$1 limit=$2 url=$3
    [[ -f "$d/$target" ]] && return
    run_step fetch curl --fail --location --max-filesize "$limit" -C - -o "$d/$target.part" "$url"
    mv "$d/$target.part" "$d/$target"
}
mkdir -p "$d/adv" "$d/dscore"
[[ -e "$d/model" ]] || ln -s ../splab3/model "$d/model"
if [[ ! -f "$d/metrics/meeteval/__init__.py" ]]; then
    run_step metrics uv pip install --target "$d/metrics" --python "$py" --no-deps meeteval==0.4.3 kaldialign==0.12.0 sortedcontainers==2.4.0 intervaltree==3.2.1 tabulate==0.10.0
fi
if [[ ! -e "$d/dscore/score.py" ]]; then
    download score.tgz 10000000 https://codeload.github.com/nryant/dscore/tar.gz/e02f949ac6592279300a2c33d03daf9e0c12fd27
    tar xzf "$d/score.tgz" -C "$d/dscore" --strip-components=1
fi
echo "e41843c25982a0ee9444a4a81a4e7e81be69252047bf59933f4ea1f72553f90a  $d/dscore/score.py" | sha256sum -c -
if [[ $(find "$d/AliMeeting/Test_Ali_far" -name '*.rttm' 2>/dev/null | wc -l) != 20 ]]; then
    download labels.tgz 50000000 https://codeload.github.com/nttcslab-sp/diar-forced-alignment/tar.gz/9527b7c64846fb38316a610f32e9d3466bd6d8b7
    tar xzf "$d/labels.tgz" -C "$d" --strip-components=1 --wildcards '*/AliMeeting/Test_Ali_far/*.rttm'
fi
if [[ ! -f "$d/freeze.json" ]]; then
    read -r repo revision weight sha < <("$py" -c 'import json
m=json.load(open("scripts/speaker_round4/audio_intel/model_manifest.json"))["models"][0]
w=m["required_files"][0]
print(m["repository"],m["revision"],w,m["sha256"][w])')
    download "adv/$weight" 30000000 "https://www.modelscope.cn/api/v1/models/$repo/repo?Revision=$revision&FilePath=$weight"
    echo "$sha  $d/adv/$weight" | sha256sum -c -
    echo "$revision" >"$d/adv/.complete"
    module links common
    [[ -f "$d/notsofar.json" ]] || module english english
    download test.tgz 1200000000 https://speech-lab-share-data.oss-cn-shanghai.aliyuncs.com/3D-Speaker/test.tar.gz
    [[ -f "$d/stress15.truth.json" ]] || module devices stage devices
    [[ -f "$d/archive.ready" ]] || module archive archive
    echo "afcd3e4f775f7e06b7d82b314915a936d3fc5af5d8d0624999a43f9f499ac35b  $d/ali.tgz" | sha256sum -c -
    if [[ $(find "$d" -name 'CN*.truth.json' | wc -l) != 30 ]]; then
        module chinese stage chinese
    fi
    module grids textscore
    module extra extract mix MTG R L_ M_ S_
    for k in eng stress CN; do
        for i in 0 1 2; do module "prep$k$i" stage "$k" "$i"; done
        PYTHONPATH="$PWD/tmp/splab3/extra:$PWD" module "gpu$k" stage "$k" gpu
        module "extra$k" held_features "$k"
    done
    for i in 0 1; do module "dev$i" dev "$i"; done
    module choose dev choose
    module cal trial cal 0 1
    module split dataset
    module freeze trial seal
fi
[[ -e "$d/noise.json" ]] || module noise diagnostic
[[ -e "$d/negatives.json" ]] || run_step negatives "$py" -m scripts.speaker_round4_negatives
[[ -e "$d/oracle.json" ]] || module oracle controls oracle
[[ -e "$d/cross.json" ]] || module cross controls devices
[[ -e "$d/repeat.json" ]] || module replay replay "$@"
read -ra names < <("$py" -c 'import json;print(*json.load(open("tmp/splab4/split.json"))["words"])')
module words words "${names[@]}"
for k in english stress mix small large chinese; do
    workers=()
    for i in 0 1 2; do
        module "blind$k$i" trial "$k" "$i" 3 &
        workers+=("$!")
    done
    failed=0
    for pid in "${workers[@]}"; do wait "$pid" || failed=1; done
    (( failed == 0 )) || exit 1
done
AUDIO_INTEL_SPEAKER_VERIFICATION_V2=1 module timing timing
PYTHONPATH="$PWD/$d/metrics:$PWD" run_step report "$py" scripts/report_speaker_round4.py
