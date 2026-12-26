"""Backfill audiobook images from selected completed task directories while the service is stopped."""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import tempfile

from audio_intel.document_images import ImageBundle
from audio_intel.document_text import extract
from audio_intel.utils import atomic_json


def backfill(root: Path, max_chars: int, archive_limit: int, *, dry_run=False, include_presentation=False,
             presentation_only=False) -> int:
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
    if not dry_run:
        reading.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=None if dry_run else reading) as temporary:
        modes = ((False, True, False, False), (False, False, False, False), (False, True, False, True),
                 (False, False, True, True), (False, False, False, True), (True, True, False, True))
        if source.suffix != '.pdf':
            modes = modes[:1]
        attempts = [(mode, 0) for mode in modes]
        if source.suffix == '.pdf':
            attempts[2:2] = [(modes[1], 9), (modes[1], 8)]
        for (legacy, preserve, legacy_figures, legacy_order), version in attempts:
            pending = Path(temporary) / "images.zip"
            with ImageBundle(pending, archive_limit) as media:
                parsed = extract(source, max_chars, archive_limit, media=media, legacy_text=legacy,
                                 preserve_text=preserve, legacy_figure_text=legacy_figures, legacy_order=legacy_order,
                                 pdf_v8=version == 8, pdf_v9=version == 9)
                if parsed["text_hash"] == checksum:
                    media.finish(checksum)
            if parsed["text_hash"] == checksum:
                break
        else:
            raise ValueError("Original text does not match the saved snapshot")
        if dry_run:
            references = sum(a['kind'] == 'note_reference' for a in parsed['annotations'])
            print(f"{root.name}: verified source, {len(parsed['headings'])} headings, {references} note references"
                  f" (legacy text: {legacy})", flush=True)
        else:
            if pending.is_file() and not presentation_only:
                os.replace(pending, reading / "document-images.zip")
            if include_presentation or presentation_only:
                atomic_json(reading / "document-presentation.json",
                            {"version": 1, "text_hash": checksum, "headings": parsed["headings"],
                             "annotations": parsed["annotations"], "inline_styles": parsed.get("inline_styles", []),
                             "display_moves": parsed.get("display_moves", []), "page_offsets": parsed.get("page_offsets", [])})
        return len(media.images)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job_directories", nargs="+", type=Path)
    parser.add_argument("--max-chars", type=int, default=5_000_000)
    parser.add_argument("--archive-limit", type=int, default=256 * 1024**2)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--include-presentation", action="store_true")
    parser.add_argument("--presentation-only", action="store_true")
    args = parser.parse_args()
    failed = False
    for root in args.job_directories:
        try:
            count = backfill(root, args.max_chars, args.archive_limit, dry_run=args.dry_run,
                             include_presentation=args.include_presentation, presentation_only=args.presentation_only)
            print(f"{root.name}: {count} images", flush=True)
        except (OSError, ValueError) as exc:
            failed = True
            print(f"{root.name}: {exc}", flush=True)
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
