"""Stream independent, offline reading documents from immutable job snapshots."""
import base64
import hashlib
import json
import re
import subprocess
import sys
import zipfile
from bisect import bisect_right
from collections import Counter, defaultdict
from functools import lru_cache
from html import escape
from pathlib import Path
from urllib.parse import quote

from .ui_theme import stylesheet
from .document_download import Sink, compact_mp3
from .document_images import placements
from .document_narration import KINDS, NarrationOptions, skipped_ranges
from .tts_text import legacy_split_text, split_text

ASSETS = Path(__file__).parent / 'assets' / 'audiobook'
IMAGE_MARK = '<!--document-image-->'
STYLE_ORDER = ('note_reference', 'url', 'page_number', 'running_header_footer',
               'toc_locator', 'bibliography', 'book_index')
INLINE_TAGS = ('sup', 'sub')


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
                image_text=()):
    """Walk source code points in order, ignoring only omitted text and whitespace."""
    cursor = 0
    ranges = []
    if times and len(times) == len(chunks):
        for chunk, (start, end) in zip(chunks, times):
            for char in chunk:
                if char.isspace():
                    continue
                omitted = False
                while cursor < len(text) and (text[cursor].isspace() or offset + cursor in skipped):
                    omitted |= offset + cursor in skipped
                    cursor += 1
                if cursor == len(text) or text[cursor] != char:
                    return marked_text(text, offset, [], [], rate, skipped, notes, headings, images, annotations, anchors,
                                       image_text)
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
        if end := heading_extent(text, at, title):
            titles.setdefault(at, (end, f'h{offset}-{position}'))
    stops = defaultdict(list)
    for at, anchor in anchors:
        stops[at-offset].append(anchor)
    for a,b,*_ in [*ranges,*merged]:
        cuts.update((a,b))
    for a,(b,_) in titles.items():
        cuts.update((a,b))
    markers = Counter(images)
    cuts.update(markers)
    cuts.update(events)
    cuts.update(stops)
    covered = sorted((max(0,a-offset), min(len(text),b-offset), identifier)
                     for a,b,identifier in image_text if a < offset+len(text) and offset < b)
    for a,b,_ in covered:
        cuts.update((a,b))
    cuts = sorted(cuts)
    parts = []
    cue = 0
    figure = 0
    figure_cues = {}
    visible_cues = set()
    active = Counter()
    closing = note_end = note_tag = None
    for a,b in zip(cuts,cuts[1:]):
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
            parts.append('<details class="note"><summary>原书注释</summary>' if omitted else
                         '<aside class="note" aria-label="原书注释">')
        active.update(events[a])
        kinds = [kind for kind in STYLE_ORDER if active[kind] > 0]
        while figure < len(covered) and covered[figure][1] <= a:
            figure += 1
        hidden = figure < len(covered) and covered[figure][0] <= a < covered[figure][1]
        while cue < len(ranges) and ranges[cue][1] <= a:
            cue += 1
        at_cue = cue < len(ranges) and ranges[cue][0] <= a
        value = '' if hidden else escape(''.join(text[a:b].split()) if 'url' in kinds else text[a:b])
        if at_cue:
            _,_,start,end = ranges[cue]
            timing = f'tabindex="0" data-at="{start/rate:.6f}" data-end="{end/rate:.6f}"'
            if hidden:
                figure_cues.setdefault(start, (len(parts), timing, covered[figure][2]))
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
        if b == note_end:
            parts.append(f'</{note_tag}>')
        if b == closing:
            parts.append('</h3>')
    parts.append(IMAGE_MARK * markers[len(text)])
    for start, (part, timing, identifier) in figure_cues.items():
        if start not in visible_cues:
            parts[part] = (f'<span class="book-image-cue" {timing} data-picture="{identifier}" '
                           f'aria-label="原图朗读位置"></span>')
    return ''.join(parts)


class Book:
    def __init__(self, job, root, files, section_id=None, limits=(5_000_000, 256*1024**2)):
        self.id = job['id']
        self.title = job['request']['document']['title']
        self.text = (root/'input/document.txt').read_text(encoding='utf-8')
        if hashlib.sha256(self.text.encode()).hexdigest() != job['request']['document']['text_hash']:
            raise ValueError('Document snapshot checksum mismatch')
        self.manifest = json.loads((root/'input/document.json').read_text(encoding='utf-8'))
        self.artifacts = {a['name']:a for a in job['result']['artifacts']}
        self.sections = [s for s in job['result']['document']['sections'] if not section_id or s['id']==section_id]
        self.paths = dict(files)
        self.source = {s['id']:s for s in self.manifest['sections']}
        self.index_dir = root / 'reading'
        self.images = []
        self.image_path = None
        for candidate in (self.index_dir / 'document-images.zip', root / 'input/document-images.zip'):
            try:
                with zipfile.ZipFile(candidate) as bundle:
                    self.images = placements(bundle, job['request']['document']['text_hash'], len(self.text))
                self.image_path = candidate
                break
            except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile):
                continue
        options = self.manifest.get('narration_options')
        self.skips = OmittedRanges(skipped_ranges(self.manifest, NarrationOptions.model_validate(options)) if options else [])
        self.headings = self.manifest.get('headings', [])
        annotations = self.manifest.get('annotations', [])
        inline_styles = self.manifest.get('inline_styles', [])
        self.replace_directory = False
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
        self.annotations = sorted({(a['start'], a['end'], a['kind']) for a in [*annotations, *inline_styles]
                                  if a['kind'] in (*KINDS, *INLINE_TAGS)})


    def html(self, sections, *, online=False, single=False, compact=False):
        title = sections[0]['title'] if single else self.title
        js = (ASSETS/'book.js').read_text(encoding='utf-8')
        css = stylesheet() + (ASSETS/'book.css').read_text(encoding='utf-8')
        digest = base64.b64encode(hashlib.sha256(js.encode()).digest()).decode()
        media = "'self'" if online else "data: blob:"
        nav_items = []
        subheads = {}
        for i, section in enumerate(sections):
            source = self.source[section['id']]
            low, high = source['start'], source['end']
            candidates = sorted((h for h in self.headings if low <= h['offset'] < high),
                                key=lambda h: (h['offset'], h['level']))
            subheads[i] = candidates
            if not self.replace_directory or not candidates and i == 0:
                level = next((h['level'] for h in candidates if h['offset']==low and h['title']==section['title']), 1)
                nav_items.append(f'<a class="section-link" data-track="{i}" data-level="{level}" href="#s{i}">{escape(section["title"])}</a>')
            for h in candidates:
                if not self.replace_directory and h['offset'] == low and h['title'] == section['title']:
                    continue
                cls = 'section-link' if self.replace_directory and h['level'] == 1 else 'subhead'
                nav_items.append(f'<a class="{cls}" data-track="{i}" data-level="{h["level"]}" href="#p{h["offset"]}-{h["level"]}">{escape(h["title"])}</a>')
        nav = ''.join(nav_items)
        heading = '<small>'+escape(self.title)+'</small>' if single and title!=self.title else ''
        first = self.source[sections[0]['id']]
        show_title = not single or self.text[first['start']:first['end']].split('\n',1)[0].strip() != title
        masthead = f'<h1>{escape(title)}</h1>' if show_title else ''
        seconds = round(sum(s['duration'] for s in sections))
        yield f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'sha256-{digest}'; img-src data:; media-src {media}; base-uri 'none'; form-action 'none'"><title>{escape(title)}</title><style>{css}</style><body data-book="{escape(self.id)}" data-single="{int(single)}"><header><button id="menu" aria-expanded="false" aria-controls="toc">☰ 目录</button><div class="font-tools"><button id="smaller" aria-label="缩小字号">A−</button><button id="font-reset" aria-label="恢复默认字号">100%</button><button id="larger" aria-label="放大字号">A+</button></div></header><nav id="toc" aria-label="章节目录"><strong>目录</strong>{nav}</nav><main>{heading}{masthead}<small>{len(sections)} 段 · {seconds//3600:02}:{seconds//60%60:02}:{seconds%60:02}</small>'''.encode()
        for i,s in enumerate(sections):
            name = s['artifact_name']
            source = self.source[s['id']]
            low, high = source['start'], source['end']
            text = self.text[low:high]
            plan = self.manifest.get('plans',{}).get(s['id'])
            split = split_text if self.manifest.get('chunking_version') == 2 else legacy_split_text
            chunks = [c['text'] for c in plan] if plan is not None else split(text)
            times = None
            try:
                checkpoint = json.loads((self.index_dir / (s['id']+'.json')).read_text(encoding='utf-8'))
                if checkpoint['version']==1 and checkpoint['sha256']==self.artifacts[name].get('sha256'):
                    samples = checkpoint['samples']
                    if isinstance(samples,list) and all(isinstance(pair,list) and len(pair)==2 and
                            all(type(n) is int for n in pair) and 0<=pair[0]<pair[1] for pair in samples):
                        if all(b <= c for (_, b), (c, _) in zip(samples,samples[1:])) and (not samples or samples[-1][1] <= (s['duration']+.001)*s['sample_rate']):
                            times = samples
            except (OSError, ValueError, TypeError, KeyError):
                pass
            chapter_heading = text.split('\n',1)[0].strip() == s['title']
            heads = list(dict.fromkeys((h['offset'],h['title']) for h in subheads[i] if
                                       low < h['offset']))
            anchors = list(dict.fromkeys((h['offset'],f'p{h["offset"]}-{h["level"]}') for h in subheads[i]))
            if chapter_heading:
                heads.append((low + text.index(s['title']), s['title']))
            images = [image for image in self.images
                      if low <= image['offset'] < high or high == len(self.text) == image['offset']]
            image_text = [(a,b,f'image-{i}-{j}') for j,image in enumerate(images)
                          for a,b in image.get('text_ranges', [])]
            body = marked_text(text,low,chunks,times,s['sample_rate'],self.skips,(),heads,
                               [image['offset']-low for image in images],
                               [(a,b,k) for a,b,k in self.annotations if low < b and a < high], anchors, image_text)
            if chapter_heading:
                tag = 'h1' if single else 'h2'
                original = f'<h3 id="h{low}-{len(heads)-1}">'
                before, _, after = body.partition(original)
                title_html, _, rest = after.partition('</h3>')
                body = before + f'<{tag}>{title_html}</{tag}>' + rest.lstrip('\n')
            src = f'/api/v1/jobs/{self.id}/artifacts/{quote(name,safe="")}' if online else ''
            subtitle = '' if single or chapter_heading or self.replace_directory and i != 0 else f'<h2>{escape(s["title"])}</h2>'
            track_title = next((h['title'] for h in subheads[i] if h['level']==1), f'第{i+1}段') if self.replace_directory else s['title']
            yield f'<section id="s{i}" data-id="{escape(s["id"])}" data-src="{src}" data-title="{escape(track_title)}">{subtitle}<button class="chapter">从本段听</button><article>'.encode()
            if images:
                with zipfile.ZipFile(self.image_path) as bundle:
                    parts = body.split(IMAGE_MARK)
                    for j, (part, item) in enumerate(zip(parts, images)):
                        yield part.encode()
                        mime = 'png' if item['name'].endswith('.png') else 'jpeg'
                        yield (f'<img class="book-image" id="image-{i}-{j}" decoding="async" alt="{escape(item["alt"])}" '
                               f'width="{item["width"]}" height="{item["height"]}" src="data:image/{mime};base64,').encode()
                        with bundle.open(item['name']) as image:
                            while block := image.read(3 * 65536):
                                yield base64.b64encode(block)
                        yield b'">'
                    yield parts[-1].encode()
            else:
                yield body.encode()
            yield b'</article></section>'
            if not online:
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
        yield ('''</main><footer><div class="now"><span id="status" role="status"></span><button id="follow" hidden>回到正在朗读</button></div><input type="range" id="seek" step=".1" min="0" max="0" value="0" aria-label="播放位置"><div class="buttons"><button id="play">开始听</button><button id="back">回听 10 秒</button><button id="speed-toggle" aria-expanded="false" aria-controls="speed-panel">倍速 1.0×</button><time></time><button id="more" aria-expanded="false">更多</button></div><div id="speed-panel" hidden><label for="speed">播放倍速</label><input id="speed" type="range" min=".5" max="3" step=".1" value="1"><button id="speed-reset">恢复 1.0×</button><label id="pitch-option"><input id="lower-pitch" type="checkbox">慢放时让声音更低沉</label></div><div id="extras" hidden><button id="prev" disabled>上一片段</button><button id="restart" disabled>重播本片段</button><button id="next" disabled>下一片段</button><button id="undo" disabled>返回跳播前</button></div></footer><audio preload="metadata"></audio><script>'''+js+'</script></body></html>').encode()

    def archive(self):
        sink = Sink()
        with zipfile.ZipFile(sink,'w',allowZip64=True) as archive:
            for section in self.sections:
                name = Path(section['artifact_name']).with_suffix('.html').name
                with archive.open(name,'w',force_zip64=True) as entry:
                    for chunk in self.html([section],single=True):
                        entry.write(chunk)
                        yield sink.drain()
                yield sink.drain()
        yield sink.drain()
