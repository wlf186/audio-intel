"""Compare retained imports against a fresh extraction without replacing library files."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import tempfile
import threading
import time
import zipfile

import psutil

from audio_intel.document_images import ImageBundle, placements
from audio_intel.document_narration import chunks_for, options_for
from audio_intel.document_pdf_lines import RADICALS
from audio_intel.document_text import extract, segment
from audio_intel.tts_text import split_text


def summary(d: dict) -> dict:
    sections = segment(d)['sections']
    options = options_for(d, None)
    sizes = Counter()
    if options:
        for section in sections:
            sizes.update(len(c['text']) for c in chunks_for(d, section, options, split_text))
    return dict(chars=len(d['text']), headings=len(d['headings']), sections=len(sections),
                paragraphs=len(d.get('boundaries', [])), chunks=sum(sizes.values()), single=sizes[1],
                annotations=Counter(a['kind'] for a in d.get('annotations', [])),
                styles=len(d.get('inline_styles', [])), warnings=len(d['warnings']))


def compare(root: Path) -> dict:
    old = json.loads((root/'parsed.json').read_bytes())
    source = next(root.glob('source.*'))
    limit = 256*1024**2
    process = psutil.Process()
    peak = process.memory_info().rss
    finished = threading.Event()

    def measure():
        nonlocal peak
        while not finished.wait(.1):
            peak = max(peak, process.memory_info().rss)

    sampler = threading.Thread(target=measure, daemon=True)
    started = time.monotonic()
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/'images.zip'
        sampler.start()
        try:
            with ImageBundle(path, limit) as bundle:
                new = extract(source, 5_000_000, limit, media=bundle)
                bundle.finish(new['text_hash'])
        finally:
            finished.set()
            sampler.join()
        elapsed = time.monotonic()-started
        previous = []
        if old.get('image_bundle'):
            with zipfile.ZipFile(root/old['image_bundle']) as archive:
                previous = placements(archive, old['text_hash'], len(old['text']))
        current = []
        if path.exists():
            with zipfile.ZipFile(path) as archive:
                current = placements(archive, new['text_hash'], len(new['text']))
        images = previous == current
        image_bytes = path.stat().st_size if path.exists() else 0
    def inventory(text):
        return Counter(''.join(text.translate(RADICALS).split()))
    fields = ['text', 'headings', 'annotations', 'boundaries', 'inline_styles', 'page_offsets', 'warnings']
    changed = [k for k in fields if old.get(k) != new.get(k)]
    # Compare per page as well, so content cannot silently cross page boundaries.
    def pages(doc):
        offsets = doc.get('page_offsets', [0])
        for low, high in zip(offsets, [*offsets[1:], len(doc['text'])]):
            yield doc['text'][low:high]

    changed_pages = []
    intact = len(old.get('page_offsets', [])) == len(new.get('page_offsets', []))
    for i, (left, right) in enumerate(zip(pages(old), pages(new)), 1):
        if left != right:
            changed_pages.append(i)
            intact &= inventory(left) == inventory(right)
    return dict(id=root.name, changed_pages=changed_pages, seconds=round(elapsed, 2), image_bytes=image_bytes, images_match=images,
                sampled_peak_rss=peak, changed=changed,
                parsed_bytes=len(json.dumps(new, ensure_ascii=False).encode()),
                pages=len(new.get('page_offsets', [])),
                inventory_match=intact,
                before=summary(old), after=summary(new))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('imports', nargs='+', type=Path)
    for directory in parser.parse_args().imports:
        print(json.dumps(compare(directory)), flush=True)
