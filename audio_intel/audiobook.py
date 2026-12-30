"""Stream independent, offline reading documents from immutable job snapshots."""
import base64
import hashlib
import json
import math
import re
import subprocess
import sys
import zipfile
from bisect import bisect_right
from collections import Counter, defaultdict
from functools import cached_property, lru_cache
from html import escape
from operator import itemgetter
from pathlib import Path
from urllib.parse import quote

from .ui_theme import stylesheet
from .document_download import Sink, compact_mp3
from .book_art import Artwork, artwork, snapshot_images
from .document_narration import KINDS, PREVIOUS_DEFAULT_KINDS, SCRIPT_DIGITS, NarrationOptions, skipped_ranges, spoken_slice
from .tts_text import legacy_split_text, split_text

ASSETS = Path(__file__).parent / 'assets' / 'audiobook'
IMAGE_MARK = '<!--document-image-->'
REFERENCE_FILENAME = 'reference-material.html'
STYLE_ORDER = ('note_reference', 'url', 'page_number', 'running_header_footer',
               'toc_locator', 'bibliography', 'book_index')
INLINE_TAGS = ('sup', 'sub')
SCRIPT_SOURCE = str.maketrans('⁰¹²³⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉', '01234567890123456789')
ENGLISH = {
    '跳到播放器': 'Skip to player', '章节目录': 'Chapter directory', '目录': 'Contents',
    '全文搜索': 'Search book', '缩小字号': 'Decrease text size', '恢复默认字号': 'Reset text size',
    '放大字号': 'Increase text size', ' 段 · ': ' sections · ', '解析版本 ': 'Extraction version ',
    '历史解析': 'Historical extraction', '音频采用任务创建时的解析': 'Audio uses the original job snapshot',
    '已修复阅读排版': 'Reading layout updated', '原书注释': 'Source note',
    '仅阅读': 'Read only', '参考资料': 'Reference material',
    '从本段听': 'Listen to this section', '放大插图': 'Zoom illustration', '插图预览': 'Illustration preview',
    '回到正在朗读': 'Follow narration', '播放位置': 'Playback position', '开始听': 'Play',
    '回听 10 秒': 'Back 10 seconds', '播放倍速': 'Playback speed', '倍速 ': 'Speed ',
    '更多': 'More', '恢复 1.0×': 'Reset to 1.0×', '慢放时让声音更低沉': 'Lower pitch at slower speeds',
    '上一片段': 'Previous cue', '重播本片段': 'Replay cue', '下一片段': 'Next cue',
    '10 秒': '10s', '倍速': 'Speed',
    '返回跳播前': 'Undo jump', '关闭': 'Close',
}


def localize(markup, locale):
    if locale == 'en':
        for source, label in ENGLISH.items():
            markup = markup.replace(source, label)
    return markup


def source_language(text):
    from collections import Counter
    sample = text[:50000]
    scripts = Counter('zh' if '\u3400' <= c <= '\u9fff' else 'en'
                      for c in sample if '\u3400' <= c <= '\u9fff' or c.isascii() and c.isalpha())
    if not scripts:
        return 'und'
    if scripts['zh'] >= .25 * scripts['en']:
        return 'zh'
    # A Latin-script sample alone does not prove that the book is in English.
    return 'en' if len(re.findall(r'\b(?:the|and|with|that|this)\b', sample, re.I)) >= 5 else 'und'


@lru_cache(maxsize=8)
def historical_presentation(path, identity, text_hash, limits):
    command = [sys.executable, '-m', 'audio_intel.document_store', str(path),
               '--max-chars', str(limits[0]), '--archive-limit', str(limits[1]),
               '--presentation-hash', text_hash]
    try:
        result = subprocess.run(command, cwd=ASSETS.parents[2], capture_output=True, timeout=45, check=True)
        return json.loads(result.stdout) if result.stdout else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


class OmittedRanges:
    def __init__(self, ranges):
        self.edges = [edge for pair in ranges for edge in pair]

    def __contains__(self, position):
        return bisect_right(self.edges, position) % 2 == 1

    def covers(self, start, end):
        index = bisect_right(self.edges, start)
        return index % 2 == 1 and end <= self.edges[index]



def heading_extent(text, at, title):
    if text.startswith(title, at):
        return at + len(title)
    # Match only complete lines while retaining the exact stored text.
    from .document_pdf_structure import title_key
    value = title_key(title)
    for match in list(re.finditer(r'[^\n]+', text[at:at+256]))[:4]:
        if title_key(text[at:at+match.end()]) == value:
            return at+match.end()
    return None


def marked_text(text, offset, chunks, times, rate, skipped, notes=(), headings=(), images=(), annotations=(), anchors=(),
                image_text=(), note_links=(), display_moves=(), reflow=False, note_destinations=(), breaks=(), verified_titles=None,
                pdf_joins=(), technical_ranges=()):
    """Walk source code points in order, ignoring only omitted text and whitespace."""
    cursor = 0
    ranges = []
    scripts = {at: kind for a, b, kind in annotations if kind in SCRIPT_DIGITS for at in range(a, b)}
    if times and len(times) == len(chunks):
        for chunk, (start, end) in zip(chunks, times):
            for char in chunk:
                if char.isspace():
                    continue
                omitted = False
                while cursor < len(text) and (text[cursor].isspace() or offset + cursor in skipped):
                    omitted |= offset + cursor in skipped
                    cursor += 1
                if cursor == len(text) or (text[cursor] != char and
                        not (offset+cursor in scripts and text[cursor] == char.translate(SCRIPT_SOURCE))):
                    return marked_text(text, offset, [], [], rate, skipped, notes, headings, images, annotations, anchors,
                                       image_text, note_links, display_moves, reflow, note_destinations, breaks, verified_titles,
                                       pdf_joins, technical_ranges)
                if ranges and ranges[-1][2] == start and not omitted:
                    ranges[-1][1] = cursor + 1
                else:
                    ranges.append([cursor, cursor+1, start, end])
                cursor += 1
    # Render text once, splitting spans at both editorial and audio boundaries.
    cuts = {0, len(text)}
    events = defaultdict(Counter)
    blocks = []
    for start, end, kind in [*((a, b, 'note_body') for a,b in notes), *annotations]:
        a, b = max(0,start-offset), min(len(text),end-offset)
        if b <= a:
            continue
        if kind == 'note_body':
            blocks.append((a, b))
        elif kind in (*STYLE_ORDER, *INLINE_TAGS):
            events[a][kind] += 1
            events[b][kind] -= 1
    merged = []
    for a,b in sorted(blocks):
        if merged and a < merged[-1][1]:
            merged[-1] = merged[-1][0], max(b, merged[-1][1])
        else:
            merged.append((a,b))
    block_start = dict(merged)
    titles = {}
    for position, (at, title) in enumerate(headings):
        at -= offset
        if end := (verified_titles or {}).get(at) or heading_extent(text, at, title):
            titles.setdefault(at, (end, f'h{offset}-{position}'))
    stops = defaultdict(list)
    for at, anchor in anchors:
        stops[at-offset].append(anchor)
    for a,b,*_ in [*ranges,*merged]:
        cuts.update((a,b))
    for a,(b,_) in titles.items():
        cuts.update((a,b))
    markers = Counter(images)
    ref_starts, ref_ends = {}, set()
    for start, end, target in note_links:
        if offset <= start < end <= offset+len(text):
            ref_starts[start-offset] = (start, target)
            ref_ends.add(end-offset)
    moved = defaultdict(list)
    removed = []
    first = bisect_right(technical_ranges, offset, key=itemgetter(1))
    for i in range(first, len(technical_ranges)):
        start, end = technical_ranges[i]
        if start >= offset+len(text):
            break
        block = max(0, start-offset), min(len(text), end-offset)
        removed.append(block)
        cuts.update(block)
    keep_breaks = set()
    for item in display_moves:
        start, end, at = (item[key]-offset for key in ('start', 'end', 'destination'))
        if 0 <= start < end <= len(text) and 0 <= at <= len(text) and skipped.covers(offset+start, offset+end):
            removed.append((start, end))
            moved[at].append((item['kind'], text[start:end]))
            cuts.update((start, end, at))
        elif pdf_joins and 0 <= start < end <= len(text):
            # Spoken page numbers (or a paragraph cut by length segmentation)
            # remain visible in place. Never glue them to a neighboring word.
            keep_breaks.update((start-1, end))
    if keep_breaks:
        pdf_joins = set(pdf_joins) - keep_breaks
    removed = OmittedRanges(sorted(removed))
    cuts.update(ref_starts)
    cuts.update(ref_ends)
    cuts.update(markers)
    cuts.update(events)
    cuts.update(stops)
    covered = sorted((max(0,a-offset), min(len(text),b-offset), identifier)
                     for a,b,identifier in image_text if a < offset+len(text) and offset < b)
    for a,b,_ in covered:
        cuts.update((a,b))
    cuts = sorted(cuts)
    parts = []
    def moved_markup(at):
        return ''.join(f'\n<span class="book-{kind}">{escape(value)}</span>\n' for kind, value in moved[at])
    cue = 0
    figure = 0
    hidden_cues = {}
    visible_cues = set()
    active = Counter()
    closing = note_end = note_tag = None
    for a,b in zip(cuts,cuts[1:]):
        parts.append(moved_markup(a))
        if a in markers:
            parts.append(IMAGE_MARK * markers[a])
        for anchor in stops[a]:
            parts.append(f'<span class="book-anchor" id="{anchor}"></span>')
        if a in titles:
            closing, anchor = titles[a]
            parts.append(f'<h3 id="{anchor}">')
        if a in block_start:
            note_end = block_start[a]
            omitted = (skipped.covers(offset+a, offset+note_end) if isinstance(skipped, OmittedRanges)
                       else all(at in skipped for at in range(offset+a, offset+note_end)))
            note_tag = 'details' if omitted else 'aside'
            identity = f' id="note-{offset+a}"' if offset+a in note_destinations else ''
            parts.append(f'<details class="note"{identity}><summary>原书注释</summary>' if omitted else
                         f'<aside class="note"{identity} aria-label="原书注释">')
        if a in ref_starts:
            start, target = ref_starts[a]
            parts.append(f'<a class="note-link" id="ref-{start}" href="#note-{target}">')
        active.update(events[a])
        kinds = [kind for kind in STYLE_ORDER if active[kind] > 0]
        while figure < len(covered) and covered[figure][1] <= a:
            figure += 1
        hidden = figure < len(covered) and covered[figure][0] <= a < covered[figure][1]
        while cue < len(ranges) and ranges[cue][1] <= a:
            cue += 1
        at_cue = cue < len(ranges) and ranges[cue][0] <= a
        source = text[a:b]
        if reflow and not kinds and not closing:
            # Only unwrap prose continuations. Preserve indented code, lists,
            # displayed equations and lines separated by a paragraph boundary.
            source = reflow_pdf_slice(text, a, b, breaks, pdf_joins)
        value = '' if hidden or a in removed else escape(''.join(source.split()) if 'url' in kinds else source)
        if at_cue:
            _,_,start,end = ranges[cue]
            timing = f'tabindex="-1" data-at="{start/rate:.6f}" data-end="{end/rate:.6f}"'
            if hidden or (technical_ranges and a in removed):
                # An explicit narration override can make an entire hidden line audible.
                hidden_cues.setdefault(start, (len(parts), timing, covered[figure][2] if hidden else None))
            elif value.strip():
                visible_cues.add(start)
                value = f'<span {timing}>{value}</span>'
        if kinds and value:
            tag = 'sup' if 'note_reference' in kinds else 'span'
            classes = ' '.join('book-'+kind for kind in kinds)
            value = f'<{tag} class="{classes}">{value}</{tag}>'
        if value and 'note_reference' not in kinds and (tag := next((t for t in INLINE_TAGS if active[t] > 0), None)):
            value = f'<{tag}>{value}</{tag}>'
        parts.append(value)
        if b in ref_ends:
            parts.append('</a>')
        if b == note_end:
            parts.append(f'</{note_tag}>')
        if b == closing:
            parts.append('</h3>')
            closing = None
    parts.append(IMAGE_MARK * markers[len(text)])
    parts.append(moved_markup(len(text)))
    for start, (part, timing, identifier) in hidden_cues.items():
        if start in visible_cues:
            continue
        if identifier is None:
            parts[part] = f'<span class="book-technical-cue" {timing} aria-label="技术标记朗读位置"></span>'
        else:
            parts[part] = (f'<span class="book-image-cue" {timing} data-picture="{identifier}" '
                           f'aria-label="原图朗读位置"></span>')
    return ''.join(parts)


def reflow_pdf_slice(text, start, end, breaks=(), pdf_joins=()):
    parts = []
    cursor = start
    for at in range(start, end):
        if text[at] == '\n' and at in pdf_joins:
            parts.append(text[cursor:at])
            cursor = at+1
            continue
        if text[at] != '\n' or at+1 in breaks or not 0 < at < len(text)-1:
            continue
        before = text[text.rfind('\n', 0, at)+1:at]
        stop = text.find('\n', at+1)
        after = text[at+1:len(text) if stop < 0 else stop]
        if (len(before) < 28 or not after or after[0].isspace() or before.startswith(('  ', '\t'))
                or re.search(r'[=≤≥{};|]|^(?:[•▪◦]|\d+[.)、]\s)', before)
                or re.search(r'^(?:[•▪◦]|\d+[.)、]\s)|[=≤≥{};|]', after)
                or not before[-1].isalnum() or not after[0].isalpha()
                or not (after[0].islower() or '\u3400' <= after[0] <= '\u9fff')):
            continue
        parts.append(text[cursor:at])
        parts.append('' if '\u3400' <= before[-1] <= '\u9fff' and '\u3400' <= after[0] <= '\u9fff' else ' ')
        cursor = at+1
    parts.append(text[cursor:end])
    return ''.join(parts)


def _duration(section: dict) -> float | None:
    value = section.get('duration')
    return value if type(value) in (int, float) and value > 0 and math.isfinite(value) else None


class Book:
    def __init__(self, job, root, files, section_id=None, limits=(5_000_000, 256*1024**2),
                 *, sections=None, include_read_only=True):
        self.root = root
        self.limits = limits
        self.text_hash = job['request']['document']['text_hash']
        self.id = job['id']
        self.title = job['request']['document']['title']
        self.text = (root/'input/document.txt').read_text(encoding='utf-8')
        if hashlib.sha256(self.text.encode()).hexdigest() != self.text_hash:
            raise ValueError('Document snapshot checksum mismatch')
        self.manifest = json.loads((root/'input/document.json').read_text(encoding='utf-8'))
        self.is_pdf = self.manifest.get('source_format') == 'pdf' or (root/'input/document-source.pdf').exists()
        self.artifacts = {a['name']:a for a in job['result']['artifacts']}
        all_sections = job['result']['document']['sections']
        self.sections = all_sections if sections is None else sections
        if section_id:
            self.sections = [s for s in all_sections if s['id'] == section_id]
        self.paths = dict(files)
        self.source = {s['id']:s for s in self.manifest['sections']}
        references = self.manifest.get('read_only_sections', [])
        self.omit_note_sections = (not include_read_only and not self.is_pdf
                                   and self.manifest.get('source_format') == 'epub'
                                   and self.manifest.get('extraction_version', 0) >= 8)
        self.read_only_count = len(references)
        self.read_only_sections = references if include_read_only and not section_id else []
        self.reading_id = self.id
        if not section_id and (len(self.sections) != len(all_sections) or (references and not include_read_only)):
            # Editions with different contents must never overwrite the original resume record.
            edition = json.dumps([[s['id'] for s in self.sections], bool(self.read_only_sections)])
            self.reading_id += ':selection:' + hashlib.sha256(edition.encode()).hexdigest()[:24]
        self.index_dir = root / 'reading'
        self.image_path, self.images = snapshot_images(root, self.text_hash, len(self.text))
        options = self.manifest.get('narration_options')
        if options:
            options = NarrationOptions.model_validate({'skip_kinds': PREVIOUS_DEFAULT_KINDS, **options})
        self.technical_ranges = self.manifest.get('technical_ranges', [])
        self.skips = OmittedRanges(skipped_ranges(self.manifest, options) if options else [])
        self.headings = self.manifest.get('headings', [])
        annotations = self.manifest.get('annotations', [])
        inline_styles = self.manifest.get('inline_styles', [])
        self.replace_directory = False
        self.display_moves = self.manifest.get('display_moves', [])
        recovered_path = self.index_dir / 'document-presentation.json'
        recovered = None
        try:
            if recovered_path.stat().st_size <= 32*1024**2:
                metadata = json.loads(recovered_path.read_text(encoding='utf-8'))
                if (metadata.get('version') == 1 and metadata.get('text_hash') == job['request']['document']['text_hash']
                        and all(isinstance(metadata.get(key), list) for key in ('headings', 'annotations', 'inline_styles'))):
                    recovered = metadata
        except (OSError, ValueError, AttributeError):
            pass
        if recovered is not None:
            headings = recovered['headings']
            self.replace_directory = (job['request']['document'].get('segmentation_mode') == 'auto'
                                      and bool(headings) and all(h['basis'] == 'toc' for h in headings)
                                      and not any(h['basis'] == 'toc' for h in self.headings))
            self.headings = headings
            annotations = recovered['annotations']
            inline_styles = recovered['inline_styles']
        elif self.manifest.get('extraction_version', 0) < 5:
            for suffix in ('.pdf', '.epub'):
                path = root / ('input/document-source'+suffix)
                try:
                    stat = path.stat()
                except OSError:
                    continue
                metadata = historical_presentation(path, (stat.st_size, stat.st_mtime_ns),
                                                   job['request']['document']['text_hash'], limits)
                if metadata:
                    headings, recovered = metadata
                    self.replace_directory = (suffix == '.pdf' and job['request']['document'].get('segmentation_mode') == 'auto'
                                              and bool(headings) and
                                              all(h['basis'] == 'toc' for h in headings) and
                                              not any(h['basis'] == 'toc' for h in self.headings))
                    self.headings = headings
                    # Presentation offsets may add information to old audio.
                    # Reuse only the frozen skip ranges for cue alignment.
                    annotations = [*annotations, *recovered]
                break
        if recovered is not None and isinstance(recovered, dict):
            self.display_moves = [m for m in recovered.get('display_moves', [])
                                  if isinstance(m, dict) and m.get('kind') in ('page_number', 'running_header_footer')
                                  and all(type(m.get(key)) is int for key in ('start', 'end', 'destination'))]
        self.presentation_recovered = recovered is not None
        self.language = self.manifest.get('source_language') or source_language(self.text)
        self.page_offsets = (self.manifest.get('page_offsets') or
                             (recovered.get('page_offsets', []) if isinstance(recovered, dict) else []))
        self.note_starts = {a['start'] for a in annotations if a['kind'] == 'note_body'}
        self.note_links = [(a['start'], a['end'], a['target_start'], a['target_end']) for a in annotations
                           if type(a.get('target_start')) is int and type(a.get('target_end')) is int
                           and 0 <= a['target_start'] < a['target_end'] <= len(self.text)]
        self.source_links = {a['start'] for a in annotations if a.get('reason') in
                             ('linked_source_entry', 'numbered_source_entry')}
        self.annotations = sorted({(a['start'], a['end'], a['kind']) for a in [*annotations, *inline_styles]
                                  if a['kind'] in (*KINDS, *INLINE_TAGS)})

    @cached_property
    def cover(self) -> Artwork | None:
        return artwork(self.root, self.text_hash, self.limits, self.image_path, self.images)

    def html(self, sections, *, online=False, single=False, compact=False, locale='zh-CN', metadata_only=False,
             reading_only=False):
        title = sections[0]['title'] if single else self.title
        if reading_only:
            title += ' · ' + localize('参考资料', locale)
        js = '\n'.join((ASSETS/name).read_text(encoding='utf-8') for name in ('stream.js', 'book.js'))
        css = stylesheet() + (ASSETS/'book.css').read_text(encoding='utf-8')
        digest = base64.b64encode(hashlib.sha256(js.encode()).digest()).decode()
        media = "'self'" if online else "data: blob:"
        entries = [(self.source[s['id']], i, s) for i, s in enumerate(sections)]
        if not single and self.read_only_sections:
            entries.extend((s, None, s) for s in self.read_only_sections)
            entries.sort(key=lambda entry: entry[0]['start'])
        nav_items = []
        subheads = {}
        names = Counter(s['title'] for _, _, s in entries)
        heading_names = Counter(h['title'] for h in self.headings)
        for source, i, section in entries:
            low, high = source['start'], source['end']
            candidates = sorted((h for h in self.headings if low <= h['offset'] < high),
                                key=lambda h: (h['offset'], h['level']))
            subheads[low] = candidates
            if i is None:
                suffix = ' · ' + localize('仅阅读', locale)
                nav_items.append(f'<a class="section-link" data-level="1" href="#r{low}">{escape(section["title"] + suffix)}</a>')
                continue
            if not self.replace_directory or not any(h['level'] == 1 for h in candidates):
                level = next((h['level'] for h in candidates if h['offset']==low and h['title']==section['title']), 1)
                suffix = self.nav_context(i, source, locale) if names[section['title']] > 1 else ''
                nav_items.append(f'<a class="section-link" data-track="{i}" data-level="{level}" href="#s{i}">{escape(section["title"] + suffix)}</a>')
            for h in candidates:
                if not self.replace_directory and h['offset'] == low and h['title'] == section['title']:
                    continue
                cls = 'section-link' if self.replace_directory and h['level'] == 1 else 'subhead'
                suffix = self.nav_context(i, {'start': h['offset']}, locale) if heading_names[h['title']] > 1 else ''
                nav_items.append(f'<a class="{cls}" data-track="{i}" data-level="{h["level"]}" href="#p{h["offset"]}-{h["level"]}">{escape(h["title"] + suffix)}</a>')
        nav = ''.join(nav_items)
        heading = '<small>'+escape(self.title)+'</small>' if single and title!=self.title else ''
        show_title = not single or self.text[entries[0][0]['start']:entries[0][0]['end']].split('\n',1)[0].strip() != title
        masthead = f'<h1>{escape(title)}</h1>' if show_title else ''
        durations = [_duration(s) for s in sections]
        total = ''
        if all(durations):
            seconds = round(sum(durations))
            total = f'{seconds//3600:02}:{seconds//60%60:02}:{seconds%60:02}'
        version = self.manifest.get('extraction_version')
        revision = self.manifest.get('analysis_revision') or (self.manifest.get('narration_options') or {}).get('analysis_revision')
        detail = f'解析版本 {version}' if version else '历史解析'
        detail += ' · 音频采用任务创建时的解析'
        if self.presentation_recovered:
            detail += ' · 已修复阅读排版'
        policy = (f"default-src 'none'; style-src 'unsafe-inline'; script-src 'sha256-{digest}'; "
                  f"img-src data:; media-src {media}; base-uri 'none'; form-action 'none'")
        header = localize("""<a class="skip-player" href="#play">跳到播放器</a>
<header>
<button id="menu" aria-expanded="false" aria-controls="toc">☰ 目录</button>
<button id="find" aria-haspopup="dialog">全文搜索</button>
<div class="font-tools">
<button id="smaller" aria-label="缩小字号">A−</button>
<button id="font-reset" aria-label="恢复默认字号">100%</button>
<button id="larger" aria-label="放大字号">A+</button>
</div></header>
<nav id="toc" aria-label="章节目录"><strong>目录</strong><button id="close-toc" aria-label="关闭">×</button>""", locale)
        info = localize(f'<small>{len(sections)} 段 · {total or "—"}</small>'
                        f'<small class="book-provenance" title="{escape(revision or "")}">{detail}</small>', locale)
        reference_class = ' class="reference-material"' if reading_only else ''
        cover = None if single or reading_only else self.cover
        icon = ''
        if cover:
            icon = ('<link rel="icon" type="image/png" sizes="64x64" href="data:image/png;base64,'
                    + base64.b64encode(cover.icon).decode('ascii') + '">')
        if reading_only:
            header = f'<nav aria-label="{localize("章节目录", locale)}">'
            info = ''
        yield (f'<!doctype html><html lang="{locale}"><meta charset="utf-8">'
               '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
               f'<meta http-equiv="Content-Security-Policy" content="{policy}">'
               f'<title>{escape(title)}</title>{icon}<style>{css}</style>'
               f'<body{reference_class} data-book="{escape(self.reading_id)}" data-single="{int(single)}">'
               f'{header}{nav}</nav><main>').encode()
        if cover:
            zoom = 'Zoom cover' if locale == 'en' else '放大封面'
            alt = 'Book cover' if locale == 'en' else '书籍封面'
            yield (f'<button class="image-zoom cover" aria-label="{zoom}">'
                   f'<img class="book-image" id="book-cover" alt="{alt}" '
                   f'width="{cover.width}" height="{cover.height}" src="data:{cover.mime};base64,').encode()
            if not metadata_only:
                for at in range(0, len(cover.data), 3*65536):
                    yield base64.b64encode(cover.data[at:at+3*65536])
            yield b'"></button>'
        yield (heading + masthead + info).encode()
        modern_pdf = self.is_pdf and self.manifest.get('extraction_version', 0) >= 9
        breaks = [b['offset'] for b in self.manifest.get('boundaries', [])] if modern_pdf else []
        joins = self.manifest.get('pdf_joins', [])
        published = [(source['start'], source['end']) for source, _, _ in entries]
        # Omitted reference chapters must not reappear as appended source excerpts.
        note_links = [link for link in self.note_links if (link[0] not in self.source_links
                          and (single or not self.omit_note_sections))
                      or any(a <= link[2] < b for a, b in published)]
        external_notes = set()
        for source, i, s in entries:
            playable = i is not None
            low, high = source['start'], source['end']
            part_id = f's{i}' if playable else f'r{low}'
            picture_key = str(i) if playable else part_id
            text = self.text[low:high]
            name = s.get('artifact_name')
            chunks = []
            times = None
            if playable:
                plan = self.manifest.get('plans', {}).get(s['id'])
                split = split_text if self.manifest.get('chunking_version') == 2 else legacy_split_text
                chunks = [c['text'] for c in plan] if plan is not None else split(text)
                times = self.cue_times(s)
            chapter_heading = text.split('\n',1)[0].strip() == s['title']
            heads = list(dict.fromkeys((h['offset'],h['title']) for h in subheads[low] if
                                       low < h['offset']))
            anchors = list(dict.fromkeys((h['offset'],f'p{h["offset"]}-{h["level"]}') for h in subheads[low]))
            verified = {}
            if modern_pdf:
                from .document_pdf_lines import key
                for h in subheads[low]:
                    at = h['offset']-low
                    end = h.get('line_end', low+text.find('\n', h.get('title_offset', h['offset'])-low))-low
                    value = text[h.get('title_offset', h['offset'])-low:end]
                    if at < end <= len(text) and key(value) == key(h['title']):
                        verified[at] = end
                        if at == 0 and h['title'] == s['title']:
                            chapter_heading = True
            if chapter_heading:
                heads.append((low if 0 in verified else low + text.index(s['title']), s['title']))
            images = [image for j, image in enumerate(self.images)
                      if (not cover or j != cover.placement) and
                      (low <= image['offset'] < high or high == len(self.text) == image['offset'])]
            image_text = [(a,b,f'image-{picture_key}-{j}') for j,image in enumerate(images)
                          for a,b in image.get('text_ranges', [])]
            if cover and cover.placement is not None:
                image_text.extend((a, b, 'book-cover') for a, b in self.images[cover.placement].get('text_ranges', []))
            links = [(a,b,c,d) for a,b,c,d in note_links if low <= a < b <= high]
            anchors.extend((c, f'note-{c}') for c in {c for _,_,c,_ in note_links if low <= c < high}
                           if c not in self.note_starts)
            body = marked_text(text,low,chunks,times,s.get('sample_rate', 1),self.skips,(),heads,
                               [image['offset']-low for image in images],
                               [(a,b,k) for a,b,k in self.annotations if low < b and a < high], anchors, image_text,
                               [(a,b,c) for a,b,c,_ in links], self.display_moves,
                               reflow=self.is_pdf, verified_titles=verified,
                               breaks={p-low for p in breaks[bisect_right(breaks, low):bisect_right(breaks, high)]},
                               pdf_joins={p-low for p in joins[bisect_right(joins, low):bisect_right(joins, high)]},
                               note_destinations={c for _,_,c,_ in self.note_links if low <= c < high},
                               technical_ranges=self.technical_ranges)
            for _,_,c,d in links:
                if c not in external_notes and not any(a <= c < b for a,b in published):
                    excerpt = spoken_slice(self.text, c, d, self.technical_ranges, reflow=False) if self.technical_ranges else self.text[c:d]
                    body += (f'<details class="note" id="note-{c}"><summary>{localize("原书注释",locale)}</summary>'
                             f'{escape(excerpt)}</details>')
                    external_notes.add(c)
            if locale == 'en':
                body = body.replace('<summary>原书注释</summary>', '<summary>Source note</summary>')
                body = body.replace('aria-label="原书注释"', 'aria-label="Source note"')
                body = body.replace('aria-label="原图朗读位置"', 'aria-label="Narration in illustration"')
                body = body.replace('aria-label="技术标记朗读位置"', 'aria-label="Narration of hidden text"')
            if chapter_heading:
                tag = 'h1' if single else 'h2'
                original = f'<h3 id="h{low}-{len(heads)-1}">'
                before, _, after = body.partition(original)
                title_html, _, rest = after.partition('</h3>')
                body = before + f'<{tag}>{title_html}</{tag}>' + rest.lstrip('\n')
            if playable:
                src = f'/api/v1/jobs/{self.id}/artifacts/{quote(name,safe="")}' if online else ''
                subtitle = '' if single or chapter_heading or self.replace_directory and i != 0 else f'<h2>{escape(s["title"])}</h2>'
                track_title = next((h['title'] for h in subheads[low] if h['level']==1), f'第{i+1}段') if self.replace_directory else s['title']
                attributes = f'data-id="{escape(s["id"])}" data-src="{src}" data-title="{escape(track_title)}"'
                attributes += f' data-duration="{durations[i] or ""}"'
                action = f'<button class="chapter" lang="{locale}">{localize("从本段听",locale)}</button>'
            else:
                subtitle = '' if chapter_heading else f'<h2>{escape(s["title"])}</h2>'
                attributes = f'data-title="{escape(s["title"])}"'
                action = ''
            yield f'<section id="{part_id}" lang="{escape(self.language)}" {attributes}>{subtitle}{action}<article>'.encode()
            if images:
                with zipfile.ZipFile(self.image_path) as bundle:
                    parts = body.split(IMAGE_MARK)
                    for j, (part, item) in enumerate(zip(parts, images)):
                        yield part.encode()
                        mime = 'png' if item['name'].endswith('.png') else 'jpeg'
                        alt = item['alt']
                        label = f'{localize("放大插图",locale)}{": " + alt if alt else ""}'
                        opener = '' if reading_only else f'<button class="image-zoom" lang="{locale}" aria-label="{escape(label)}">'
                        yield (opener + f'<img class="book-image" id="image-{picture_key}-{j}" loading="lazy" decoding="async" alt="{escape(alt)}" '
                               f'width="{item["width"]}" height="{item["height"]}" src="data:image/{mime};base64,').encode()
                        if not metadata_only:
                            # A corrupt optional illustration (including an old
                            # jacket still in the text) must not truncate audio.
                            try:
                                with bundle.open(item['name']) as image:
                                    while block := image.read(3 * 65536):
                                        yield base64.b64encode(block)
                            except (zipfile.BadZipFile, EOFError):
                                pass
                        yield b'">' if reading_only else b'"></button>'
                    yield parts[-1].encode()
            else:
                yield body.encode()
            yield b'</article></section>'
            if playable and not online and not metadata_only:
                yield b'<script type="application/octet-stream" id="audio'+str(i).encode()+b'">'
                if compact:
                    remainder = b''
                    for block in compact_mp3([(name, self.paths[name])]):
                        data = remainder + block
                        end = len(data) - len(data) % 3
                        yield base64.b64encode(data[:end])
                        remainder = data[end:]
                    if remainder:
                        yield base64.b64encode(remainder)
                else:
                    with self.paths[name].open('rb') as audio:
                        while block := audio.read(3*65536):
                            yield base64.b64encode(block)
                yield b'</script>'
        if reading_only:
            yield b'</main></body></html>'
            return
        controls = localize("""</main>
<footer>
<div class="now">
<span id="status" role="status"></span>
<button id="scope" hidden>
<span id="scope-name"></span><time></time>
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 8h16l-4-4M20 16H4l4 4"/></svg>
</button>
</div>
<input type="range" id="seek" step=".1" min="0" max="0" value="0" aria-label="播放位置">
<div class="buttons">
<button id="play">
<svg viewBox="0 0 24 24" aria-hidden="true"><path class="start" d="M6 4l13 8-13 8z"/><path class="pause" d="M6 5h4v14H6zM14 5h4v14h-4z"/></svg>
<span id="play-label">开始听</span></button>
<button id="back" aria-label="回听 10 秒" title="回听 10 秒">
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4v6h6M4 10a8.5 8.5 0 1 1 1 7"/></svg>10 秒</button>
<button id="speed-toggle" aria-expanded="false" aria-controls="speed-panel">
<span id="rate"></span><span class="wide">倍速</span>
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 15 6-6 6 6"/></svg></button>
<button id="follow" hidden aria-label="回到正在朗读" title="回到正在朗读">
<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="7.5"/><circle cx="12" cy="12" r="2"/><path d="M12 2v3m0 14v3M2 12h3m14 0h3"/></svg>
<span class="wide">回到正在朗读</span></button>
<button id="more" aria-expanded="false" aria-controls="extras" aria-label="更多" title="更多">
<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="19" cy="12" r="1.6"/></svg></button>
</div>
<div id="speed-panel" hidden>
<label for="speed">播放倍速</label>
<input id="speed" type="range" min=".5" max="3" step=".1" value="1">
<button id="speed-reset">恢复 1.0×</button>
<label id="pitch-option">
<input id="lower-pitch" type="checkbox">慢放时让声音更低沉</label>
</div>
<div id="extras" hidden>
<button id="prev" disabled>上一片段</button>
<button id="restart" disabled>重播本片段</button>
<button id="next" disabled>下一片段</button>
<button id="undo" disabled>返回跳播前</button>
</div>
</footer>
<dialog id="search-dialog" aria-labelledby="search-label">
<form method="dialog">
<button aria-label="关闭">×</button>
</form>
<label id="search-label" for="search-query">全文搜索</label>
<input id="search-query" type="search" maxlength="100">
<p id="search-status" role="status">
</p>
<ol id="search-results">
</ol>
</dialog>
<dialog id="image-dialog" aria-label="插图预览">
<form method="dialog">
<button aria-label="关闭" autofocus>×</button>
</form>
<img alt="">
</dialog>
<audio preload="metadata">
</audio>
<script>""", locale)
        yield (controls + js + "</script></body></html>").encode()

    def cue_times(self, section):
        try:
            checkpoint = json.loads((self.index_dir / (section['id']+'.json')).read_text(encoding='utf-8'))
            if checkpoint['version'] != 1 or checkpoint['sha256'] != self.artifacts[section['artifact_name']].get('sha256'):
                return None
            samples = checkpoint['samples']
            if (isinstance(samples, list) and all(isinstance(pair, list) and len(pair) == 2
                    and all(type(n) is int for n in pair) and 0 <= pair[0] < pair[1] for pair in samples)
                    and all(b <= c for (_, b), (c, _) in zip(samples, samples[1:]))
                    and (not samples or samples[-1][1] <= (section['duration']+.001)*section['sample_rate'])):
                return samples
        except (OSError, ValueError, TypeError, KeyError):
            pass
        return None

    def archive(self, *, locale='zh-CN'):
        sink = Sink()
        with zipfile.ZipFile(sink,'w',allowZip64=True) as archive:
            for section in self.sections:
                name = Path(section['artifact_name']).with_suffix('.html').name
                with archive.open(name,'w',force_zip64=True) as entry:
                    for chunk in self.html([section],single=True,locale=locale):
                        entry.write(chunk)
                        yield sink.drain()
                yield sink.drain()
            if self.read_only_sections:
                with archive.open(REFERENCE_FILENAME, 'w', force_zip64=True) as entry:
                    for chunk in self.html([], locale=locale, reading_only=True):
                        entry.write(chunk)
                        yield sink.drain()
                yield sink.drain()
        yield sink.drain()

    def nav_context(self, index, source, locale):
        page = source.get('page_start') or (bisect_right(self.page_offsets, source['start']) if self.page_offsets else 0)
        end = source.get('page_end') or page
        if page:
            pages = str(page) if end == page else f'{page}–{end}'
            return f' · p. {pages}' if locale == 'en' else f' · 第 {pages} 页'
        return f' · Section {index+1}' if locale == 'en' else f' · 第 {index+1} 段'

    def estimate(self, *, locale='zh-CN', include_zip=True):
        def b64(size):
            return (size + 2)//3*4

        art = self.cover
        sources = [self.source[s['id']] for s in self.sections] + self.read_only_sections
        image_bytes = moved_bytes = 0
        if self.images:
            ranges = sorted((s['start'], s['end']) for s in sources)
            starts = [a for a, _ in ranges]
            with zipfile.ZipFile(self.image_path) as archive:
                for i, image in enumerate(self.images):
                    at = image['offset']
                    part = bisect_right(starts, at)-1
                    if part < 0:
                        continue
                    end = ranges[part][1]
                    if not (at < end or at == end == len(self.text)):
                        continue
                    size = b64(archive.getinfo(image['name']).file_size)
                    image_bytes += size
                    if art and i == art.placement:
                        moved_bytes = size

        sizes = [self.paths[s['artifact_name']].stat().st_size for s in self.sections]
        compact_sizes = [round(d*4000) if (d := _duration(s)) else size
                         for s, size in zip(self.sections, sizes)]
        original = sum(b64(size) + 84 for size in sizes)
        compact = sum(b64(size+1024) + 84 for size in compact_sizes)
        overhead = image_bytes - moved_bytes + (b64(len(art.data)) if art else 0)
        overhead += sum(map(len, self.html(self.sections, locale=locale, metadata_only=True)))
        apic = len(art.jpeg) + 24 if art else 0
        estimates = {
            'original_bytes': original+overhead, 'compact_bytes': compact+overhead,
            'mp3_original_bytes': sum(sizes) + apic, 'mp3_compact_bytes': sum(compact_sizes) + apic,
            'read_only_count': self.read_only_count, 'has_cover': art is not None,
        }
        if include_zip:
            zip_overhead = sum(sum(map(len, self.html([s], single=True, locale=locale, metadata_only=True)))
                               + 240 + 2*len(s['artifact_name'].encode()) for s in self.sections)
            if self.read_only_sections:
                zip_overhead += (sum(map(len, self.html([], locale=locale, metadata_only=True, reading_only=True)))
                                 + 240 + 2*len(REFERENCE_FILENAME))
            estimates['chapters_bytes'] = original + image_bytes + zip_overhead
        return estimates
