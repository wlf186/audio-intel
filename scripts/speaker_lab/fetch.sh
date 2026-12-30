#!/usr/bin/env bash
set -eu
mkdir -p tmp/splab
cd tmp/splab
fetch(){
  [ -s "$2" ] && return
  curl --fail --location --retry 3 --connect-timeout 20 --speed-limit 1024 --speed-time 90 -C - -o "$2.part" -sS "$1"
  mv "$2.part" "$2"
}
u=https://groups.inf.ed.ac.uk/ami
fetch "$u/ICSICorpusAnnotations/ICSI_original_transcripts.zip" icsi.zip
for id in Bmr028 Bro024 Bmr013 Bmr018 Bro021; do
  fetch "$u/ICSIsignals/NXT/$id.interaction.wav" "$id.wav"
done
fetch https://speech-lab-share-data.oss-cn-shanghai.aliyuncs.com/AliMeeting/openlr/Eval_Ali.tar.gz ali.tgz
