"""Offline document extraction and lossless, versioned text partitioning.

Offsets always address the canonical spoken text, never the source byte stream.
Splitting does not strip slices: joining all sections reproduces that text exactly.
"""
from __future__ import annotations

import bisect
import hashlib
import json
import posixpath
import re
import unicodedata
import zipfile
from contextlib import ExitStack
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

VERSION = 3
BOOK_VERSION = 9
PDF_BOOK_VERSION = 10
FORMATS = {".epub", ".txt", ".pdf", ".md", ".markdown", ".docx", ".xlsx", ".pptx"}
CHAPTER = re.compile(r"^(?:第[〇零一二三四五六七八九十百千万两\d]+[章节回卷部篇]|(?:chapter|part|section)\s+(?:\d+|[ivxlcdm]+)\b|\d+(?:\.\d+){0,3}[、.．\s]+\S)", re.I)
ABBREVIATIONS = {"mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "etc", "fig", "no", "e.g", "i.e"}


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def decode_text(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("gb18030")
    if "\x00" in text:
        raise ValueError("Text encoding is unsupported; save as UTF-8 / 请将文本保存为 UTF-8")
    return text.replace("\r\n", "\n").replace("\r", "\n")


NOTE_LABEL = re.compile(r"(?:\[\d{1,4}\]|〔\d{1,4}〕|[0-9]{1,4}|[*†‡]+)")
NOTE_CLASS = re.compile(r"(?:footnote|endnote)s?[0-9]*", re.I)


class HtmlText(HTMLParser):
    """Preserve block boundaries without splitting inline spans into paragraphs."""
    blocks = {"p", "div", "aside", "section", "article", "li", "blockquote", "tr", "h1", "h2", "h3", "h4", "h5", "h6"}
    literals = {"code", "samp", "kbd"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.length = 0
        self.anchors: dict[str, int] = {}
        self.headings: list[dict[str, Any]] = []
        self.current_heading: tuple[str, int, int] | None = None
        self.links: list[tuple[int, int, str]] = []
        self.open_link: tuple[int, str] | None = None
        self.note_blocks: dict[int, int] = {}
        self.skip = 0
        self.omitted = 0
        self.image_elements = 0
        self.cover_page = False
        self.annotations: list[dict[str, Any]] = []
        self.note_stack: list[tuple[str, int, str | None, str]] = []
        self.fnrefs: set[int] = set()
        self.note_styles: dict[int, tuple[int, str]] = {}
        self.superscripts: list[tuple[int, int]] = []
        self.inline_styles: list[dict[str, Any]] = []
        self.code: list[tuple[int, int]] = []
        self.code_depth = 0
        self.images: list[tuple[int, str, str]] = []

    def append(self, text: str) -> None:
        self.parts.append(text)
        self.length += len(text)

    def boundary(self) -> None:
        if self.parts and not self.parts[-1].endswith("\n\n"):
            self.append("\n\n")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "svg:image":
            tag = "image"
        attributes = dict(attrs)
        if tag in {"script", "style", "head", "nav", "pre"}:
            self.skip += 1
            if tag in {"nav", "pre"}:
                self.omitted += 1
        if self.skip:
            return
        if tag in self.blocks:
            self.boundary()
        if tag in self.literals:
            self.code_depth += 1
        semantic = (attributes.get('epub:type', '') + ' ' + attributes.get('role', '')).split()
        if "cover" in semantic or "doc-cover" in semantic:
            self.cover_page = True
        kind = 'note_body' if any(v in semantic for v in ('footnote','endnote','rearnote','doc-footnote','doc-endnote')) else 'note_reference' if any(v in semantic for v in ('noteref','doc-noteref')) else None
        if any(v in semantic for v in ('pagebreak', 'doc-pagebreak')):
            kind = 'page_number'
        classes = (attributes.get('class') or '').lower().split()
        note_class = next((v for v in classes if NOTE_CLASS.fullmatch(v)), '')
        if not note_class and 'note-item' in classes:
            note_class = 'note-item'
        if tag not in {'br','img','hr','input','meta','link'}:
            self.note_stack.append((tag, self.length, kind, note_class))
        if 'fnref' in classes:
            self.fnrefs.add(self.length)
        if tag == "a" and attributes.get("href"):
            self.open_link = (self.length, attributes["href"])
        if tag == "br":
            self.append("\n")
        if tag in {"td", "th"}:
            self.append(" ")
        if tag == "img":
            self.omitted += 1
            self.image_elements += 1
        if tag in {"img", "image"}:
            source = attributes.get("src") or attributes.get("href") or attributes.get("xlink:href")
            if source:
                self.images.append((self.length, source, attributes.get("alt") or attributes.get("aria-label") or ""))
        anchor = attributes.get("id") or attributes.get("name")
        if anchor:
            self.anchors.setdefault(anchor, self.length)
        if re.fullmatch(r"h[1-6]", tag):
            self.current_heading = tag, self.length, len(self.parts)

    def handle_endtag(self, tag: str) -> None:
        if tag == "svg:image":
            tag = "image"
        if tag in {"script", "style", "head", "nav", "pre"} and self.skip:
            self.skip -= 1
            return
        if self.skip:
            return
        if tag == "a" and self.open_link:
            start, href = self.open_link
            self.links.append((start, self.length, href))
            self.open_link = None
        if self.note_stack and self.note_stack[-1][0] == tag:
            _, start, kind, note_class = self.note_stack.pop()
            if tag in self.literals:
                self.code_depth -= 1
                if not self.code_depth and self.length > start:
                    self.code.append((start, self.length))
            if tag in {"p", "div", "li", "aside"} and self.length > start:
                self.note_blocks.setdefault(start, self.length)
                if note_class:
                    self.note_styles[start] = self.length, note_class
            if tag == 'sup' and self.length > start:
                self.superscripts.append((start, self.length))
            if tag in {'sup', 'sub'} and self.length > start:
                self.inline_styles.append({'start': start, 'end': self.length, 'kind': tag})
            if kind and self.length > start and (kind != 'page_number' or
                    re.fullmatch(r'\s*(?:[0-9]+|[ivxlcdm]+)\s*', ''.join(self.parts)[start:self.length], re.I)):
                self.annotations.append({'start':start,'end':self.length,'kind':kind,'reason':'semantic_html_note'})
        if self.current_heading and self.current_heading[0] == tag:
            _, start, part_index = self.current_heading
            title = "".join(self.parts[part_index:]).strip()
            self.headings.append({"offset": start, "title": title[:200], "level": int(tag[1]), "basis": "heading"})
            self.current_heading = None
        if tag in self.blocks:
            self.boundary()

    def handle_data(self, data: str) -> None:
        if not self.skip:
            # Whitespace in XHTML source is layout, not an extra paragraph.
            self.append(re.sub(r"\s+", " ", data))


def _xml(data: bytes) -> Any:
    from defusedxml import ElementTree
    return ElementTree.fromstring(data)


def _member(base: str, reference: str) -> tuple[str, str]:
    parsed = urlsplit(reference)
    if parsed.scheme or parsed.netloc or parsed.query:
        raise ValueError("External EPUB resources are unsupported")
    name = posixpath.normpath(posixpath.join(posixpath.dirname(base), unquote(parsed.path)) if parsed.path else base)
    if name.startswith(("/", "../")) or "\\" in name:
        raise ValueError("Unsafe EPUB member path")
    return name, unquote(parsed.fragment)


def _epub_package(archive: zipfile.ZipFile, archive_limit: int):
    infos = archive.infolist()
    if len(infos) > 10000 or sum(i.file_size for i in infos) > archive_limit:
        raise ValueError("EPUB expanded size or member count exceeds the limit")
    if len({i.filename for i in infos}) != len(infos):
        raise ValueError("EPUB contains duplicate members")
    container = _xml(archive.read("META-INF/container.xml"))
    opf = next(n.attrib["full-path"] for n in container.iter() if n.tag.endswith("}rootfile"))
    opf, _ = _member("root", opf)
    package = _xml(archive.read(opf))
    manifest = {n.attrib["id"]: n.attrib for n in package.iter() if n.tag.endswith("}item")}
    return opf, package, manifest


def _epub(path: Path, max_chars: int, archive_limit: int, media=None) -> dict[str, Any]:
    if not zipfile.is_zipfile(path):
        with path.open('rb') as source:
            prefix = source.read(512).lstrip().lower()
        if prefix.startswith((b'<!doctype html', b'<html')):
            raise ValueError("下载到的是网页，请重新获取有效 EPUB / Downloaded file is a web page, not an EPUB")
        raise ValueError("EPUB 文件不完整或格式无效，请重新获取 / Invalid EPUB archive")
    with zipfile.ZipFile(path) as archive:
        opf, package, manifest = _epub_package(archive, archive_limit)
        if media is not None:
            from .document_cover import epub_cover
            cover = epub_cover(archive, opf, package, manifest)
        title = next((n.text for n in package.iter() if n.tag.endswith("}title") and n.text), path.stem)
        language = next((n.text.strip() for n in package.iter() if n.tag.endswith("}language") and n.text), "")
        parts: list[str] = []
        headings: list[dict[str, Any]] = []
        files: list[dict[str, Any]] = []
        annotations: list[dict[str, Any]] = []
        anchors: dict[tuple[str, str], int] = {}
        warnings: list[str] = []
        length = 0
        links = {}
        blocks = {}
        note_styles = {}
        fnrefs = set()
        superscripts = []
        inline_styles = []
        code = []
        embedded = set()
        seen: set[str] = set()
        for ref in (n for n in package.iter() if n.tag.endswith("}itemref")):
            name, _ = _member(opf, manifest[ref.attrib["idref"]]["href"])
            if name in seen:
                continue
            seen.add(name)
            parser = HtmlText()
            parser.feed(decode_text(archive.read(name)))
            text = "".join(parser.parts)
            if media is not None:
                for at, reference, alt in parser.images:
                    try:
                        image, _ = _member(name, reference)
                        info = archive.getinfo(image)
                        if info.file_size > archive_limit or media.total_bytes >= media.byte_limit:
                            raise ValueError("Image exceeds archive budget")
                        offset = length + (at if text.strip() else 0)
                        if (image, offset) not in embedded and media.raster(archive.read(info), offset, alt):
                            embedded.add((image, offset))
                            if cover and not media.cover and name == cover.page and image == cover.asset:
                                media.cover = media.images[-1]
                    except (ValueError, KeyError, OSError, RuntimeError, zipfile.BadZipFile):
                        media.omitted += 1
            for start, end, href in parser.links:
                label = text[start:end].strip()
                if NOTE_LABEL.fullmatch(label) or any(a['kind'] == 'note_reference' and a['start'] == start and a['end'] == end
                                                       for a in parser.annotations):
                    try:
                        target = _member(name, href)
                    except ValueError:
                        continue
                    if target[1]:
                        links[length+start] = (target, label, length+end)
            fnrefs.update(length+p for p in parser.fnrefs)
            blocks.update({length+start:length+end for start,end in parser.note_blocks.items()})
            note_styles.update({length+start:(length+end, style) for start,(end,style) in parser.note_styles.items()})
            superscripts.extend((length+start, length+end) for start,end in parser.superscripts)
            code.extend((length+start, length+end) for start,end in parser.code)
            inline_styles.extend({**a, "start": length+a["start"], "end": length+a["end"]}
                                 for a in parser.inline_styles)
            anchors[name, ""] = length
            anchors.update({(name, key): length + offset for key, offset in parser.anchors.items()})
            if not text.strip():
                # Image-only chapter title pages still locate TOC boundaries at
                # the next spoken character; keep their anchors in reading order.
                if media is None or not parser.images:
                    warnings.append(f"{name}: no spoken text / 此文件无可朗读文字")
                continue
            files.append({"offset": length, "title": parser.headings[0]["title"] if parser.headings else f"Part {len(files) + 1}", "basis": "spine", "level": 1})
            annotations.extend({**a, "start":length+a["start"], "end":length+a["end"]} for a in parser.annotations)
            headings.extend({**h, "offset": length + h["offset"]} for h in parser.headings)
            omitted = parser.omitted - parser.image_elements if media else parser.omitted
            if omitted > 0:
                warnings.append(f"{name}: {omitted} non-narrated elements / 部分元素未朗读")
            parts.append(text + "\n\n")
            length += len(text) + 2
            if length > max_chars:
                raise ValueError("Document text exceeds the configured limit")
        if media is not None and cover and not media.cover and media.total_bytes < media.byte_limit:
            try:
                media.raster(archive.read(cover.asset), None, "")
            except (OSError, KeyError, RuntimeError, ValueError, zipfile.BadZipFile):
                media.omitted += 1
        toc: list[dict[str, Any]] = []
        ncx = next((i for i in manifest.values() if i.get("media-type") == "application/x-dtbncx+xml"), None)
        nav = next((i for i in manifest.values() if "nav" in i.get("properties", "").split()), None)

        def add(reference: str, label: str, level: int, base: str) -> None:
            try:
                name, fragment = _member(base, reference)
                offset = anchors.get((name, fragment))
                if offset is None:
                    warnings.append(f"Unresolved TOC entry / 无法定位目录项: {label[:100]}")
                else:
                    toc.append({"offset": offset, "title": label[:200], "level": level, "basis": "toc"})
            except ValueError:
                warnings.append("External or unsafe TOC entry ignored / 已忽略外部或无效目录链接")

        if nav:
            name, _ = _member(opf, nav["href"])
            root = _xml(archive.read(name))
            nav_roots = [n for n in root.iter() if n.tag.endswith("}nav") and "toc" in " ".join(n.attrib.values()).split()]

            def walk_nav(node: Any, level: int = 0) -> None:
                if node.tag.endswith("}ol"):
                    level += 1
                if node.tag.endswith("}a") and node.attrib.get("href"):
                    add(node.attrib["href"], "".join(node.itertext()).strip(), max(1, level), name)
                for child in node:
                    walk_nav(child, level)

            for node in nav_roots:
                walk_nav(node)
        if not toc and ncx:
            name, _ = _member(opf, ncx["href"])

            def walk_ncx(node: Any, level: int = 0) -> None:
                if node.tag.endswith("}navPoint"):
                    level += 1
                    content = next((n for n in node if n.tag.endswith("}content")), None)
                    label = next((n for n in node if n.tag.endswith("}navLabel")), None)
                    if content is not None:
                        add(content.attrib.get("src", ""), "".join(label.itertext()).strip() if label is not None else "", level, name)
                for child in node:
                    walk_ncx(child, level)

            walk_ncx(_xml(archive.read(name)))
        text = "".join(parts)
        structure = toc or headings or files
        from .document_epub_notes import recover
        from .document_epub_links import recover_printed_links
        items = {p: end for p, (end, style) in note_styles.items() if style == 'note-item'}
        for p in items:
            del note_styles[p]
        for p in fnrefs & links.keys():
            dest = anchors.get(links[p][0])
            if dest in blocks and dest not in note_styles:
                items.setdefault(dest, blocks[dest])
        _epub_notes(text, structure, links, anchors, blocks, note_styles, superscripts, annotations)
        risks = []
        technical = recover_printed_links(text, structure, headings, blocks, annotations, code, risks)
        # The weaker plain-number heuristic must not reinterpret ambiguous printed links.
        printed = {p for p, _, _ in risks}
        printed.update(a["start"] for a in annotations if a["reason"].startswith("epub_printed_"))
        risks.extend(recover(text, structure, items, links, anchors, annotations, printed))
        return {"_epub_code": code, **({"technical_ranges": technical} if technical else {}),
                **({"note_risks": sorted(set(risks))} if risks else {}),
                "title": title, "text": text, "headings": structure, "warnings": warnings,
                "annotations": annotations, "inline_styles": inline_styles,
                "source_language": language if re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", language) else None}



def _epub_notes(text, headings, links, anchors, blocks, styles, superscripts, annotations):
    note_ranges = []
    sorted_heads = sorted(headings, key=lambda h: h['offset'])
    for h in sorted_heads:
        if re.fullmatch(r'(?i)(?:footnotes?|endnotes?|notes(?: and references)?|脚注|注释)', h['title'].strip()):
            end = next((peer['offset'] for peer in sorted_heads if peer['offset'] > h['offset']
                        and peer['level'] <= h['level']), len(text))
            note_ranges.append((h['offset'], end))

    def in_notes(at):
        return any(start <= at < end for start, end in note_ranges)

    # Some publishers put the destination ID on an inline anchor inside a
    # styled note paragraph. Resolve that paragraph before pairing a reference.
    style_starts = sorted(styles)
    semantic = {a['start']: a['end'] for a in annotations if a['kind'] == 'note_body'}
    semantic_starts = sorted(semantic)
    styled_notes = set()
    for start, (target, label, end) in links.items():
        at = anchors.get(target)
        if at is None or at == start:
            continue
        index = bisect.bisect_right(semantic_starts, at)-1
        semantic_start = semantic_starts[index] if index >= 0 else None
        back = links.get(at)
        reciprocal = back and back[1] == label and anchors.get(back[0]) == start and blocks.get(at, 0) > back[2]
        index = bisect.bisect_right(style_starts, at)-1
        note_start = style_starts[index] if index >= 0 else None
        style_end = styles[note_start][0] if note_start is not None else 0
        linked_style = note_start is not None and at < style_end and (in_notes(at) or reciprocal)
        if semantic_start is not None and at < semantic[semantic_start] and not semantic_start <= start < semantic[semantic_start]:
            low, high = semantic_start, semantic[semantic_start]
        elif linked_style and start < at:
            low, high = note_start, style_end
        elif reciprocal and start < at:
            low, high = at, blocks[at]
        else:
            continue
        if low < high:
            annotations.append({'start': start, 'end': end, 'kind': 'note_reference', 'reason': 'resolved_epub_note',
                                'target_start': low, 'target_end': high})
            styled_notes.add((low, high))

    chapters = [(h['offset'], int(m[1])) for h in sorted_heads if not in_notes(h['offset'])
                and (m := re.match(r'^(\d{1,2})[.:]\s+\S', h['title']))]
    chapter_starts = [start for start, _ in chapters]
    section_labels = {}
    for low, high in note_ranges:
        page_entries = [match.span() for match in re.finditer(
            r'(?im)^[ \t]*Page (?:[0-9]+|[ivxlcdm]+)\b[^\n]*', text[low:high])]
        if len(page_entries) >= 3:
            styled_notes.update((low+a, low+b) for a,b in page_entries)
        chapter = None
        for start in style_starts[bisect.bisect_left(style_starts, low):bisect.bisect_left(style_starts, high)]:
            end, style = styles[start]
            value = text[start:end].strip()
            match = re.match(r'^(\d{1,4})[.)]?[ \t]+\S', value)
            if style == 'endnote1' and match:
                title = next((h['title'] for h in sorted_heads if h['title'].startswith(match[1]+'. ')), '')
                note_title = match[1]+'. '+value[match.end(1):].lstrip(' .)\t')
                if title and ' '.join(title.split()).casefold() == ' '.join(note_title.split()).casefold():
                    chapter = int(match[1])
                    continue
            if value:
                styled_notes.add((start, end))
            if chapter is not None and match:
                section_labels.setdefault(chapter, set()).add(match[1])
    for start, end in superscripts:
        index = bisect.bisect_right(chapter_starts, start)-1
        label = text[start:end]
        if index >= 0 and not in_notes(start) and label in section_labels.get(chapters[index][1], ()):
            before = text[max(0, start-12):start].rstrip(' \t').rstrip(')）]】')
            if before and before[-1] in '.!?。！？’”':
                annotations.append({'start': start, 'end': end, 'kind': 'note_reference', 'reason': 'epub_chapter_endnote'})
    annotations.extend({'start': start, 'end': end, 'kind': 'note_body', 'reason': 'resolved_epub_note'}
                       for start, end in sorted(styled_notes))


def _markdown(text: str) -> dict[str, Any]:
    from markdown_it import MarkdownIt
    text, citation_count = re.subn(r"\ue200cite\ue202[^\ue200\ue201\n]*\ue201", "", text)
    # CommonMark otherwise consumes footnote-looking definitions as invisible
    # link definitions. Keep their content in the extraction/annotation surface.
    text = re.sub(r'(?m)^\[\^([^\]\n]+)\]:([^\n]*(?:\n[ \t]+[^\n]+)*)',
                  lambda m: '\\[^' + m[1] + ']:' + re.sub(r'\n[ \t]+', ' ', m[2]), text)
    tokens = MarkdownIt("commonmark").enable("table").parse(text)
    parts: list[str] = []
    headings: list[dict[str, Any]] = []
    warnings: list[str] = ["Exported citation control markers omitted / 导出引用控制标记未朗读"] if citation_count else []
    length = 0
    heading_level: int | None = None

    def inline(children: list[Any]) -> str:
        result = []
        for child in children:
            if child.type in {"text", "code_inline"}:
                result.append(child.content)
            elif child.type in {"softbreak", "hardbreak"}:
                result.append("\n")
            elif child.type == "image":
                warnings.append("Image omitted / 图片未朗读")
            elif child.type == "html_inline":
                parser = HtmlText(); parser.feed(child.content)
                result.append("".join(parser.parts))
        return "".join(result)

    for token in tokens:
        if token.type == "heading_open":
            heading_level = int(token.tag[1])
        elif token.type == "inline":
            value = inline(token.children or [])
            if heading_level is not None:
                headings.append({"offset": length, "title": value[:200], "level": heading_level, "basis": "heading"})
                heading_level = None
            parts.append(value + "\n\n"); length += len(value) + 2
        elif token.type in {"fence", "code_block"}:
            warnings.append("Code block omitted / 代码块未朗读")
        elif token.type == "html_block":
            parser = HtmlText(); parser.feed(token.content)
            value = "".join(parser.parts)
            headings.extend({**h, "offset": length + h["offset"]} for h in parser.headings)
            parts.append(value + "\n\n"); length += len(value) + 2
    return {"text": "".join(parts), "headings": headings, "warnings": warnings}


def _plain_headings(text: str, *, pdf: bool = False) -> list[dict[str, Any]]:
    items = []
    for match in re.finditer(r"(?m)^[^\n]+", text):
        line = match[0].strip()
        numbered_bar = pdf and re.match(r"^\d{1,3}\s*[｜|]\s*[^\d\s]", line)
        if numbered_bar and re.search(r"[=|｜]", line[numbered_bar.end():]):
            numbered_bar = None  # Absolute-value expressions are not headings.
        if pdf and re.match(r"^\d", line) and not numbered_bar:
            # PDF text extraction does not retain heading styles. Numeric list
            # items, equations and page furniture must not become chapters.
            continue
        if len(line) <= 100 and (CHAPTER.match(line) or numbered_bar) and not re.search(r"[.·…]{2,}\s*\d+\s*$", line):
            if numbered_bar and items and items[-1]["title"] == line:
                continue
            items.append({"offset": match.start(), "title": line, "level": 1, "basis": "heading"})
    return items if len(items) > 1 else []


def extract(path: Path, max_chars: int, archive_limit: int, *, media=None, legacy_text: bool = False,
            preserve_text: bool = False, legacy_figure_text: bool = False, legacy_order: bool = False,
            pdf_v8: bool = False, pdf_v9: bool = False) -> dict[str, Any]:
    suffix = path.suffix.lower()
    modern = suffix == ".pdf" and not (legacy_text or legacy_order or preserve_text or pdf_v8)
    v10 = modern and not pdf_v9
    if suffix not in FORMATS:
        raise ValueError("Unsupported document format")
    if suffix in {".docx", ".xlsx", ".pptx"}:
        from .document_office import extract_office
        result = extract_office(path, max_chars, archive_limit)
    elif suffix == ".epub":
        result = _epub(path, max_chars, archive_limit, media)
    elif suffix == ".pdf":
        from pypdf import PdfReader
        from .document_pdf_lines import normalize, pair_columns
        if v10:
            from .document_pdf_lines import pair_columns_v10
            from .document_pdf_flow import repair_glyphs, resolve_flow
            from .document_pdf_references import resolve_references, warn_unresolved_references
        reader = PdfReader(path)
        if reader.is_encrypted:
            from pypdf.constants import UserAccessPermissions as Access
            if not reader.decrypt(""):
                raise ValueError("PDF requires an opening password / PDF 需要打开密码，请提供可直接读取的版本")
            permissions = reader.user_access_permissions
            if permissions is None or not permissions & (Access.EXTRACT | Access.EXTRACT_TEXT_AND_GRAPHICS):
                raise ValueError("PDF permissions restrict text reading / PDF 权限限制文本读取")
        pages = []; offsets = []; length = 0; warnings = []; layouts = []
        from .document_pdf import page_text, analyze, repair_order, margin_moves, reorder_margins
        with ExitStack() as resources:
            rendered = None
            if media is not None or not legacy_text:
                import pypdfium2
                from .document_pdf_images import page_has_scan, page_images, text_bounds
                try:
                    rendered = resources.enter_context(pypdfium2.PdfDocument(path))
                except pypdfium2.PdfiumError:
                    if media is not None:
                        media.omitted += 1
            contents_continues = False
            for number, page in enumerate(reader.pages, 1):
                offsets.append(length)
                text, layout = page_text(page)
                if not legacy_text:
                    bounds = (lambda rows: text_bounds(rendered, number - 1, rows)) if rendered is not None else None
                    previous_contents = contents_continues
                    original = text
                    text, layout, contents_continues, uncertain = repair_order(
                        text, layout, page, contents_continues=contents_continues, column_bounds=bounds,
                        legacy_order=legacy_order)
                    # Give proven contents, lists and multi-column repairs precedence.
                    if modern and not contents_continues and original == text:
                        paired = (pair_columns_v10(text, layout, page, previous_contents, reader=reader, index=number-1)
                                  if v10 else pair_columns(text, layout, page, previous_contents))
                        if paired:
                            text, layout, contents_continues, uncertain = paired
                    if uncertain:
                        warnings.append(f"Page {number}: uncertain list layout / 此页列表顺序有待核对")
                    if v10:
                        text, layout = repair_glyphs(rendered, number-1, text, layout, warnings)
                layouts.append(layout)
                pages.append(text)
                length += len(text) + 2
                if length > max_chars + archive_limit:
                    raise ValueError("Document text exceeds the configured limit")
            source = {"text": "".join(page + "\n\n" for page in pages), "page_offsets": offsets}
            moves = margin_moves(source, layouts) if not legacy_text else []
            moves_by_page = {}
            for move in moves:
                moves_by_page.setdefault(move['page'], []).append(move)
            original_offsets, offsets = offsets, []
            length = 0
            for number, (text, layout) in enumerate(zip(pages, layouts), 1):
                offsets.append(length)
                if not (legacy_text or legacy_order or preserve_text):
                    text, layout = reorder_margins(text, layout, moves_by_page.get(number, ()), original_offsets[number-1])
                if rendered is not None and media is not None:
                    try:
                        text, layout = page_images(rendered, number - 1, media, length, text, layout,
                                                   legacy=legacy_text, preserve_text=preserve_text,
                                                   legacy_figure_text=legacy_figure_text, legacy_order=legacy_order, v10=v10)
                    except (pypdfium2.PdfiumError, ValueError, OSError, IndexError):
                        media.omitted += 1
                layouts[number-1] = layout
                text += "\n\n"
                text = re.sub(r"[\u2f00-\u2fdf]", lambda m: unicodedata.normalize("NFKC", m[0]), text)
                if modern:
                    text = normalize(text)
                if (not text.strip() and rendered is not None
                        and not (media and media.images and media.images[-1]["offset"] == length)
                        and page_has_scan(rendered, number-1)):
                    warnings.append(f"Page {number}: no text; OCR may be required / 此页无文字，可能需要 OCR")
                if "\ufffd" in text:
                    warnings.append(f"Page {number}: replacement characters / 此页有乱码")
                pages[number-1] = text
                length += len(text)
                if length > max_chars:
                    raise ValueError("Document text exceeds the configured limit")
        headings = []

        def outline(items: list[Any], level: int = 1) -> None:
            for item in items:
                if isinstance(item, list):
                    outline(item, level + 1)
                else:
                    try:
                        page = reader.get_destination_page_number(item)
                        if page is not None and 0 <= page < len(offsets):
                            headings.append({"offset": offsets[page], "title": str(item.title)[:200], "level": level, "basis": "toc"})
                    except (ValueError, KeyError):
                        warnings.append("Invalid PDF bookmark / 无效 PDF 书签")
        outline(reader.outline)
        text = "".join(pages)
        result = {"text": text, "headings": headings or _plain_headings(text, pdf=True), "warnings": warnings, "page_offsets": offsets}
        if legacy_order or preserve_text:
            result['display_moves'] = margin_moves({"text": text, "page_offsets": offsets}, layouts)
        analyze(result, layouts, reader=reader, modern=modern)
        from .document_pdf_structure import (linked_pdf_notes, linked_web_addresses, numbered_sections, recover_contents,
                                             recover_layout_headings, reject_furniture_headings, superscript_references,
                                             math_scripts, warn_printed_page_gaps, warn_unlinked_chapter_notes)
        reject_furniture_headings(result, layouts)
        recover_layout_headings(result, layouts, reader)
        recover_contents(result, layouts, reader)
        warn_printed_page_gaps(result, layouts)
        numbered_sections(result, layouts)
        linked_web_addresses(result, reader)
        if not (legacy_text or legacy_order):
            import pypdfium2
            try:
                with pypdfium2.PdfDocument(path) as glyphs:
                    math_scripts(result, glyphs)
            except pypdfium2.PdfiumError:
                pass
        if re.search(r'(?im)^[ \t]*(?:sources|notes and references|资料来源|footnotes?|脚注)[ \t]*$', text[len(text)//2:]):
            import pypdfium2
            try:
                with pypdfium2.PdfDocument(path) as glyphs:
                    superscript_references(result, glyphs)
                    linked_pdf_notes(result, reader, glyphs)
            except pypdfium2.PdfiumError:
                pass
        warn_unlinked_chapter_notes(result)
        if v10:
            resolve_references(result, layouts, reader)
            resolve_flow(result, layouts)
    else:
        text = decode_text(path.read_bytes())
        result = _markdown(text) if suffix in {".md", ".markdown"} else {"text": text, "headings": _plain_headings(text), "warnings": []}
    if not result["text"].strip():
        raise ValueError("No readable text; scanned documents require OCR / 无可读正文，请先进行 OCR")
    if len(result["text"]) > max_chars:
        raise ValueError("Document text exceeds the configured limit")
    result.setdefault("title", path.stem)
    book_versions = {".pdf": PDF_BOOK_VERSION if v10 else 9 if modern else 8, ".epub": BOOK_VERSION}
    result["version"] = book_versions.get(suffix, VERSION) if not legacy_text else VERSION
    result["text_hash"] = hashlib.sha256(result["text"].encode()).hexdigest()
    if media is not None and media.omitted:
        result["warnings"].append(f"{media.omitted} images could not be included / {media.omitted} 处图片未能保留")
    if media is not None and getattr(media, "uncertain_pages", []):
        pages = ', '.join(map(str, media.uncertain_pages))
        result["warnings"].append(f"Illustrations need review on PDF pages {pages} / 这些 PDF 页的插图有待核对")
    result["warnings"] = list(dict.fromkeys(result["warnings"]))
    result["source_format"] = suffix.lstrip(".")
    from .document_narration import finish_analysis
    finish_analysis(result)
    if v10:
        warn_unresolved_references(result)
    return result


def _boundaries(text: str) -> tuple[list[list[int]], list[int]]:
    paragraphs = [m.end() for m in re.finditer(r"\n[^\S\n]*\n+", text)]
    sentences = []; sentence_lines = []
    for match in re.finditer(r"[。！？!?;；.]([\"'”’」』）》】]*)(\s*)", text):
        at = match.start()
        if text[at] == ".":
            if at and at + 1 < len(text) and text[at - 1].isdigit() and text[at + 1].isdigit():
                continue
            prefix = re.search(r"[\w.]+$", text[max(0, at - 30):at])
            word = prefix[0].lower() if prefix else ""
            if word in ABBREVIATIONS or len(word) == 1 or (at + 1 < len(text) and not text[at + 1].isspace()):
                continue
        (sentence_lines if "\n" in match[2] else sentences).append(match.end())
    lines = [m.end() for m in re.finditer(r"\n", text)]
    words = [m.end() for m in re.finditer(r"[^\S\n]+", text)]
    return [paragraphs, sentence_lines, sentences, lines], words


def _near(points: list[int], low: int, high: int, target: int) -> int | None:
    start, end = bisect.bisect_left(points, low), bisect.bisect_right(points, high)
    if start == end:
        return None
    middle = bisect.bisect_left(points, target, start, end)
    return min(points[max(start, middle - 1):min(end, middle + 1)], key=lambda p: (abs(p - target), p))


def length_sections(text: str, target: int, base: int = 0) -> list[dict[str, Any]]:
    boundaries, words = _boundaries(text)
    names = ["paragraph", "sentence", "sentence", "newline"]
    pieces = []; start = 0
    while start < len(text):
        if len(text) - start <= int(1.2 * target):
            cut, basis = len(text), "remainder"
        else:
            low, high, goal = start + int(.8 * target), start + int(1.2 * target), start + target
            cut = None; basis = "forced"
            for candidates, name in zip(boundaries, names):
                cut = _near(candidates, low, high, goal)
                if cut is not None:
                    basis = name; break
            if cut is None:
                following = [(p[bisect.bisect_right(p, high)], name) for p, name in zip(boundaries, names) if bisect.bisect_right(p, high) < len(p) and p[bisect.bisect_right(p, high)] <= start + 2 * target]
                if following:
                    cut, basis = min(following)
            if cut is None:
                cut = _near(words, low, high, goal)
                if cut is not None:
                    basis = "word"
            if cut is None:
                cut = min(start + 2 * target, len(text))
                while cut > start + target and cut < len(text) and (unicodedata.combining(text[cut]) or text[cut] == "\u200d" or text[cut - 1] == "\u200d"):
                    cut -= 1
                if cut == len(text):
                    basis = "remainder"
        pieces.append({"start": start + base, "end": cut + base, "basis": basis})
        start = cut
    if len(pieces) > 1 and pieces[-1]["end"] - pieces[-1]["start"] < .2 * target and pieces[-1]["end"] - pieces[-2]["start"] <= 2 * target:
        pieces[-2]["end"] = pieces[-1]["end"]; pieces.pop()
    return pieces


def segment(document: dict[str, Any], mode: str = "auto", target: int = 10000, max_sections: int = 2000) -> dict[str, Any]:
    if mode not in {"auto", "length"} or not 1000 <= target <= 50000:
        raise ValueError("Use auto/length and a target of 1000–50000 characters")
    text = document["text"]
    headings = sorted(document.get("headings", []), key=lambda h: (h["offset"], h["level"]))
    # A global title is a wrapper; the shallowest repeated level is the main level.
    levels = sorted({h["level"] for h in headings})
    level = next((n for n in levels if sum(h["level"] == n for h in headings) > 1), levels[0] if levels else 1)
    selected = {h["offset"]: h for h in reversed(headings) if h["level"] == level and 0 <= h["offset"] < len(text)}
    if document.get('source_format') == 'epub' and document.get('version', 0) >= 5 and level == 1:
        nested = []
        in_notes = False
        for h in headings:
            if h['level'] == 1:
                in_notes = bool(re.fullmatch(r'(?i)(?:footnotes?|endnotes?|notes.*|bibliography|index|脚注|注释)',
                                             h['title'].strip()))
            elif not in_notes and h['basis'] == 'toc' and h['level'] == 2 and re.match(
                    r'(?i)^(?:chapter\s+|\d{1,2}[.:]\s+|第[一二三四五六七八九十0-9]+章)', h['title']):
                nested.append(h)
        if len(nested) >= 2:
            for h in nested:
                if 0 <= h['offset'] < len(text):
                    selected[h['offset']] = h
    if len(selected) < 2:
        selected = {}  # A lone document title is not a reliable chapter structure.
    pieces = []
    if mode == "auto" and selected:
        positions = sorted(selected)
        if positions[0] > 0:
            prefix = text[:positions[0]]
            # Keep wrapper titles with the first chapter; preserve a real preface.
            wrapper_text = "\n".join(h["title"] for h in headings if h["offset"] < positions[0])
            if not prefix.strip() or re.sub(r"\s", "", prefix) == re.sub(r"\s", "", wrapper_text):
                selected[0] = selected.pop(positions[0]); positions[0] = 0
            else:
                pieces.extend({**p, "title": "前置正文 / Preface"} for p in length_sections(prefix, target))
        for index, start in enumerate(positions):
            end = positions[index + 1] if index + 1 < len(positions) else len(text)
            pieces.append({"start": start, "end": end, "title": selected[start]["title"], "basis": selected[start]["basis"]})
    else:
        pieces = length_sections(text, target)
    # Whitespace remains in the canonical text, but must never become a TTS item.
    nonempty = []
    pending_start = None
    for piece in pieces:
        if not text[piece["start"]:piece["end"]].strip():
            if pending_start is None:
                pending_start = piece["start"]
            continue
        if pending_start is not None:
            piece["start"] = pending_start
            pending_start = None
        nonempty.append(piece)
    if not nonempty:
        raise ValueError("Document contains no speakable text / 文档没有可朗读正文")
    if pending_start is not None:
        nonempty[-1]["end"] = len(text)
    merged = len(nonempty) != len(pieces)
    pieces = nonempty
    if len(pieces) > max_sections:
        raise ValueError("Too many sections; use length mode or increase the target length / 分段过多，请改用按字数切分或增大目标字数")
    revision = digest([document.get("version", 1), document["text_hash"], mode, target])
    if merged:
        revision = digest([revision, "nonempty-v1", [(p["start"], p["end"]) for p in pieces]])
    for index, piece in enumerate(pieces, 1):
        piece.update({"id": digest([revision, piece["start"], piece["end"]])[:24], "index": index, "char_count": piece["end"] - piece["start"]})
        piece.setdefault("title", f"第{index}段 / Section {index}")
        if document.get("page_offsets"):
            piece["page_start"] = bisect.bisect_right(document["page_offsets"], piece["start"])
            piece["page_end"] = bisect.bisect_right(document["page_offsets"], max(piece["start"], piece["end"] - 1))
    assert "".join(text[p["start"]:p["end"]] for p in pieces) == text
    return {"preview_revision": revision, "segmentation_mode": mode, "target_section_chars": target, "sections": pieces, "total_chars": len(text), "section_count": len(pieces)}
