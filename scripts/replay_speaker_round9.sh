#!/usr/bin/env bash
# Offline only. Requires the local round-eight data and ASR environment.
set -euo pipefail
umask 077
round9() { bash scripts/run_speaker_round9.sh "$@"; }
round9 audit
round9 prepare-large
round9 prepare-large mix5
round9 fresh
round9 negatives
for phase in dev one two; do
    round9 "real$phase" AD short
done
round9 review
round9 refresh
for phase in dev one two large mix5; do
    round9 "$phase" GA dense
done
round9 final dev one two large mix5
round9 final prepare fresh
round9 check
round9 routes
round9 controls
round9 cleanup
for kind in short long quiet; do
    round9 cost "$kind"
done
round9 hot
round9 cost reference
round9 hot reuse
round9 repeat
round9 summary
