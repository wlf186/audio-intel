"""Compare imports or a deduplicated library corpus without writing to the library.

Pass --corpus DATA_DIR to include sources retained only in job snapshots. PDF
baselines then come from fresh v9 runs. Positional import directories still use
saved baselines unless --pdf-v9 is requested. Output is JSON Lines with 1-based
page numbers. Risk pages require review, integrity failures exit nonzero.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter
from collections.abc import Iterator
import hashlib
import json
from pathlib import Path
import threading
import time
import zipfile

import psutil

from audio_intel.document_images import ImageBundle, placements
from audio_intel.document_pdf_lines import RADICALS
from audio_intel.document_text import extract, FORMATS
from scripts.document_parse_audit import compact, page_ranges, source_evidence, summary

LIMIT = 256 * 1024**2


class ByteCounter:
    """A streaming ZIP destination. Exercise real encoders without retaining their output."""

    def __init__(self):
        self.size = 0

    def write(self, data: bytes) -> int:
        self.size += len(data)
        return len(data)

    def flush(self) -> None:
        pass


def fresh(source: Path, *, pdf_v9: bool = False) -> tuple[dict, list[dict], int]:
    output = ByteCounter()
    # Never point the encoder's on-disk destination at the real source.
    bundle = ImageBundle(Path(), LIMIT)
    with zipfile.ZipFile(output, 'w') as archive:
        bundle.archive = archive
        parsed = extract(source, 5_000_000, LIMIT, media=bundle, pdf_v9=pdf_v9)
        bundle.finish(parsed['text_hash'])
    return parsed, sorted(bundle.images, key=lambda item: item['offset']), output.size if bundle.assets else 0


def baseline(source: Path, pdf_v9: bool) -> tuple[dict, list[dict], str]:
    root = source.parent
    if pdf_v9 and source.suffix.lower() == '.pdf':
        old, images, _ = fresh(source, pdf_v9=True)
        return old, images, 'pdf_v9'
    if source.stem == 'document-source':
        # Historical job manifests contain only the selected sections, not a full parse.
        old, images, _ = fresh(source)
        return old, images, 'fresh_replay'
    old = json.loads((root/'parsed.json').read_bytes())
    images = []
    if old.get('image_bundle'):
        path = (root / old['image_bundle']).resolve()
        if path.parent != root.resolve():
            raise ValueError('Image bundle outside import directory')
        with zipfile.ZipFile(path) as archive:
            images = placements(archive, old['text_hash'], len(old['text']))
    return old, images, 'retained'


def _items(doc: dict, images: list[dict]) -> Counter:
    """Compare semantic content by page. An offset shift alone is not a changed skip."""
    offsets = doc.get('page_offsets') or [0]
    items = Counter()
    for a in doc.get('annotations', []):
        content = compact(doc['text'][a['start']:a['end']])
        items[bisect_right(offsets, a['start']), a['kind'], content] += 1
    for start, end in doc.get('technical_ranges', []):
        items[bisect_right(offsets, start), 'technical', compact(doc['text'][start:end])] += 1
    for image in images:
        items[bisect_right(offsets, image['offset']), 'image', image['name']] += 1
    return items


def _delta(items: Counter) -> dict:
    counts = {}
    for (page, kind, _), n in items.items():
        counts.setdefault(kind, Counter())[page] += n
    return {k: dict(count=v.total(), pages=sorted(v)) for k, v in counts.items()}


def changes(old: dict, new: dict, previous: list[dict], current: list[dict]) -> dict:
    fields = ['text', 'headings', 'annotations', 'boundaries', 'inline_styles',
              'page_offsets', 'pdf_joins', 'display_moves', 'warnings', 'technical_ranges']
    changed = [k for k in fields if old.get(k) != new.get(k)]
    changed_pages, reordered_pages, inventory_errors = [], [], []
    same_size = len(old.get('page_offsets', [])) == len(new.get('page_offsets', []))
    for i, ((a, b), (c, d)) in enumerate(zip(page_ranges(old), page_ranges(new)), 1):
        left, right = old['text'][a:b], new['text'][c:d]
        if left == right:
            continue
        changed_pages.append(i)
        left, right = compact(left.translate(RADICALS)), compact(right.translate(RADICALS))
        if Counter(left) != Counter(right):
            inventory_errors.append(i)
        elif left != right:
            reordered_pages.append(i)
    prior, now = _items(old, previous), _items(new, current)
    return dict(changed=changed, changed_pages=changed_pages, images_match=previous == current,
                inventory_match=same_size and not inventory_errors, inventory_errors=inventory_errors,
                reordered_pages=reordered_pages, added=_delta(now - prior), removed=_delta(prior - now))


def compare_source(source: Path, *, pdf_v9: bool = False) -> dict:
    process = psutil.Process()
    peak = process.memory_info().rss
    finished = threading.Event()

    def measure():
        nonlocal peak
        while not finished.wait(.1):
            peak = max(peak, process.memory_info().rss)

    sampler = threading.Thread(target=measure, daemon=True)
    sampler.start()
    try:
        old, previous, reference = baseline(source, pdf_v9)
        started = time.monotonic()
        new, current, image_bytes = fresh(source)
        elapsed = time.monotonic() - started
        evidence = source_evidence(source)
        delta = changes(old, new, previous, current)
        before = summary(old, previous, evidence)
        after = summary(new, current, evidence)
        errors = list(after['errors'])
        if not delta['inventory_match']:
            errors.append('character_inventory')
        return dict(seconds=round(elapsed, 2), image_bytes=image_bytes, temporary_bytes=0,
                    sampled_peak_rss=peak, parsed_bytes=len(json.dumps(new, ensure_ascii=False).encode()),
                    format=source.suffix[1:], baseline=reference, pages=len(new.get('page_offsets', [])),
                    source_links={k: sum(c.total() for c in evidence[k].values()) for k in ('markers', 'locators')},
                    source_rows=sum(map(len, evidence['rows'].values())),
                    before=before, after=after, errors=errors, **delta)
    finally:
        finished.set()
        sampler.join()


def compare(root: Path, *, pdf_v9: bool = False) -> dict:
    return dict(id=root.name, **compare_source(next(root.glob('source.*')), pdf_v9=pdf_v9))


def corpus(data: Path) -> Iterator[tuple[str, Path]]:
    """Prefer the retained import when a job snapshot has the same source bytes."""
    seen = set()
    for pattern in ('documents/*/source.*', 'jobs/*/input/document-source.*'):
        for path in sorted(data.glob(pattern)):
            if path.suffix.lower() not in FORMATS or not path.is_file() or not path.resolve().is_relative_to(data.resolve()):
                continue
            if path.stem == 'source' and not (path.parent/'parsed.json').is_file():
                continue
            with path.open('rb') as source:
                digest = hashlib.file_digest(source, 'sha256').hexdigest()
            if digest not in seen:
                seen.add(digest)
                yield digest, path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('imports', nargs='*', type=Path)
    parser.add_argument('--corpus', type=Path, metavar='DATA_DIR')
    parser.add_argument('--pdf-v9', action='store_true', help='Compare PDFs to a fresh v9 extraction')
    args = parser.parse_args(argv)
    if bool(args.imports) == bool(args.corpus):
        parser.error('Pass either import directories or --corpus DATA_DIR')
    status = 0
    if args.corpus:
        entries = corpus(args.corpus)
    else:
        entries = ((root.name, next(root.glob('source.*'), None)) for root in args.imports)
    count = 0
    for identifier, source in entries:
        count += 1
        try:
            if source is None:
                raise FileNotFoundError('Missing document source')
            result = compare_source(source, pdf_v9=args.pdf_v9 or bool(args.corpus))
        except Exception as exc:
            # Exceptions from document parsers may contain private source text.
            result = {'errors': [type(exc).__name__]}
        print(json.dumps(dict(id=identifier, **result)), flush=True)
        if result['errors']:
            status = 1
    if not count:
        parser.error('No retained documents found')
    return status


if __name__ == '__main__':
    raise SystemExit(main())
