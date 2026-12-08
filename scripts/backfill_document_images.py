"""Backfill audiobook images from selected completed task directories while the service is stopped."""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import tempfile

from audio_intel.document_images import ImageBundle
from audio_intel.document_text import extract


def backfill(root: Path, max_chars: int, archive_limit: int) -> int:
    source = next((root / "input" / f"document-source{suffix}" for suffix in (".epub", ".pdf")
                   if (root / "input" / f"document-source{suffix}").is_file()), None)
    if source is None:
        return 0
    if not source.resolve().is_relative_to(root.resolve()):
        raise ValueError("Document source is outside its task directory")
    text = (root / "input/document.txt").read_text(encoding="utf-8")
    checksum = hashlib.sha256(text.encode()).hexdigest()
    reading = root / "reading"
    if not reading.resolve().is_relative_to(root.resolve()):
        raise ValueError("Reading folder is outside its task directory")
    reading.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=reading) as temporary:
        pending = Path(temporary) / "images.zip"
        with ImageBundle(pending, archive_limit) as media:
            parsed = extract(source, max_chars, archive_limit, media=media, legacy_text=True)
            if parsed["text_hash"] != checksum:
                raise ValueError("Original text does not match the saved snapshot")
            media.finish(checksum)
        if pending.is_file():
            os.replace(pending, reading / "document-images.zip")
        return len(media.images)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job_directories", nargs="+", type=Path)
    parser.add_argument("--max-chars", type=int, default=5_000_000)
    parser.add_argument("--archive-limit", type=int, default=256 * 1024**2)
    args = parser.parse_args()
    failed = False
    for root in args.job_directories:
        try:
            count = backfill(root, args.max_chars, args.archive_limit)
            print(f"{root.name}: {count} images", flush=True)
        except (OSError, ValueError) as exc:
            failed = True
            print(f"{root.name}: {exc}", flush=True)
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
