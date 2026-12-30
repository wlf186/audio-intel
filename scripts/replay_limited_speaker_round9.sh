#!/usr/bin/env bash
# Follow-up to replay_speaker_round9.sh within the same lab budget.
set -euo pipefail
umask 077
round9() { bash scripts/run_speaker_round9.sh "$@"; }
round9 prepare-large
round9 prepare-large mix5
for phase in dev one two large mix5; do
    round9 limited "$phase"
done
round9 cleanup
round9 full short
round9 full repeat
round9 confirm
round9 acceptance
round9 cleanup
