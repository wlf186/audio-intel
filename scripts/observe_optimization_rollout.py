#!/usr/bin/env python3
"""Record or inspect the first 20 new optimization runs for this local deployment.

Run with the service environment or set AUDIO_INTEL_LOG_DIR and AUDIO_INTEL_DATA_DIR
to the deployed paths. Status opens existing diagnostics read-only.
"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audio_intel import optimization_rollout as rollout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--chapters', action='store_true', help='Select the separate chapter manuscript cohort')
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('start').add_argument('--revision', required=True)
    commands.add_parser('status')
    args = parser.parse_args()
    if args.action == 'start':
        rollout.start(args.revision, chapters=args.chapters)
    print(json.dumps(rollout.report(chapters=args.chapters), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
