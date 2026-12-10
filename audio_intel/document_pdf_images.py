"""Place and rasterize independently bounded illustrations from PDF pages."""
from __future__ import annotations

from contextlib import closing
import math
import re

import pypdfium2 as pdf
from pypdfium2 import raw

from .document_images import MAX_SIDE
from .document_pdf import _baseline_groups, _edit_rows

CAPTION = re.compile(r'^\s*(?:图\s*\d|fig(?:ure)?\.?\s+(?:\d|[IVXLCDM]+[-–]|[A-Z]-))', re.I)
OBJECT_TYPES = [raw.FPDF_PAGEOBJ_IMAGE, raw.FPDF_PAGEOBJ_FORM, raw.FPDF_PAGEOBJ_PATH]
MAX_OBJECTS = 5000


def _bounds(obj):
    box = obj.get_bounds()
    parent = obj.parent
    while isinstance(parent, pdf.PdfObject):
        box = parent.get_matrix().on_rect(*box)
        parent = parent.parent
    return box


def _intersection(a, b):
    return (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))


def _area(box):
    return max(0, box[2]-box[0]) * max(0, box[3]-box[1])


def _union(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def _artwork_regions(bbox, rows, paths, scanned, *, first_page):
    x0, y0, x1, y1 = bbox
    width, height = x1-x0, y1-y0
    body = [r for r in rows if y0+.12*height < r['y'] < y1-.12*height]
    if scanned:
        if first_page and (len(_baseline_groups(body)) <= 18 and sum(len(r['text']) for r in body) <= 360):
            return [(max(scanned, key=_area), False)]
        # A large gap above a caption can identify a chart in a scan. Use OCR
        # layout to keep the crop clear of running text and the caption itself.
        candidates = []
        for row in body:
            if not CAPTION.match(row['text']):
                continue
            bottom = row['y'] + max(8, row['size']*1.3)
            above = [r['y'] for r in rows if r['y'] > bottom+5]
            top = min(above, default=y1-.07*height) - 5
            if .09*height <= top-bottom <= .65*height:
                candidates.append(((x0+.075*width, bottom, x1-.075*width, top), False))
        if len(body) <= 2 and len(rows) <= 4 and all(r['y'] < y0+.16*height for r in rows):
            bottom = max((r['y']+max(12, r['size']*1.4) for r in rows), default=y0)
            return [((x0, bottom, x1, y1), False)]
        return candidates
    if not paths or len(body) > 22:
        return []
    # On a dedicated illustration page, the artwork occupies its own band.
    # Exclude margin rules and text boxes before considering the path group.
    interior = [b for b in paths if y0+.16*height <= b[1] <= b[3] <= y1-.15*height
                and b[2]-b[0] < .87*width
                and not any(len(r['text']) >= 5 and b[0]-2 <= r['x'] and b[2] >= r['x']+10 and
                            b[1]-3 <= r['y'] <= b[3]+2 for r in body)]
    if first_page and len(body) <= 18 and any(_area(b) > .40*_area(bbox) for b in paths):
        return [(bbox, False)]
    if len(interior) < 5:
        return []
    box = _union(interior)
    if ((box[2]-box[0] < .12*width and (box[2]-box[0] < 22 or box[3]-box[1] < 16))
            or box[3]-box[1] < 6 or _area(box) > .47*_area(bbox)
            or sum(len(r['text']) for r in body if box[1] <= r['y'] <= box[3]) > 65
            or not any(12 <= box[1]-r['y'] <= .28*height and len(r['text']) >= 12 for r in body)):
        return []
    return [(_intersection((box[0]-4, box[1]-4, box[2]+4, box[3]+4), bbox), False)]


def _regions(page, bbox, rows, *, first_page=False):
    from itertools import islice

    objects = list(islice(page.get_objects(OBJECT_TYPES, max_depth=8), MAX_OBJECTS + 1))
    if len(objects) > MAX_OBJECTS:
        raise ValueError("Too many PDF graphics objects")
    images = []
    scanned = []
    for obj in objects:
        if obj.type == raw.FPDF_PAGEOBJ_IMAGE:
            box = _intersection(_bounds(obj), bbox)
            pixels = obj.get_px_size()
            if min(pixels) >= 12 and _area(box) >= .80 * _area(bbox):
                scanned.append(box)
            if box[2] - box[0] >= 24 and box[3] - box[1] >= 15 and _area(box) < .80 * _area(bbox):
                if min(pixels) >= 12 or pixels == (1, 1):
                    images.append((box, pixels))
    figures = []
    forms = [obj for obj in objects if obj.type == raw.FPDF_PAGEOBJ_FORM and obj.level == 0]
    for obj in forms:
        box = _intersection(_bounds(obj), bbox)
        if box[2] - box[0] < 24 or box[3] - box[1] < 15 or _area(box) >= .80 * _area(bbox):
            continue
        placeholders = [rect for rect, size in images if size == (1, 1)
                        and _area(_intersection(rect, box)) >= .88 * max(_area(box), _area(rect))]
        captioned = any(CAPTION.match(row['text']) and 0 <= box[1] - row['y'] <= 2.7 * row['size']
                        and box[0] - 40 <= row['x'] <= box[2] for row in rows)
        if not placeholders and not captioned:
            continue
        # A raster placeholder or a caption is evidence of a figure only
        # when the corresponding Form actually paints vector paths.
        paths = list(islice(page.get_objects([raw.FPDF_PAGEOBJ_PATH], form=obj, max_depth=8), 2))
        if len(paths) == 2:
            figures.append((placeholders[0] if placeholders else box, True))
    for box, pixels in images:
        if pixels != (1, 1):
            figures.append((box, False))
    paths = [_intersection(_bounds(obj), bbox) for obj in objects if obj.type == raw.FPDF_PAGEOBJ_PATH
             and obj.level == 0]
    figures.extend(_artwork_regions(bbox, rows, paths, scanned, first_page=first_page))
    regions = []
    for box, vector in sorted(figures, key=lambda item: (not item[1], -_area(item[0]))):
        if not any(_area(_intersection(box, other)) >= .9 * min(_area(box), _area(other)) for other, _ in regions):
            regions.append((box, vector))
    return sorted(regions, key=lambda item: (-item[0][3], item[0][0]))


def _inside_rows(page, regions, rows):
    """Match only full, non-caption text objects contained in accepted figures."""
    candidates = {}
    with closing(page.get_textpage()) as textpage:
        for obj in page.get_objects([raw.FPDF_PAGEOBJ_TEXT], max_depth=8, textpage=textpage):
            bounds = _bounds(obj)
            if _area(bounds) and any(_area(_intersection(box, bounds)) >= .985 * _area(bounds) for box in regions):
                value = obj.extract().strip()
                if value:
                    candidates.setdefault(value, []).append(bounds)
    return {row['start'] for row in rows if not CAPTION.match(row['text']) and
            sum(box[0] - 3 <= row['x'] <= box[2] + 3 and box[1] - 3 <= row['y'] <= box[3] + 3
                for box in candidates.get(row['text'], [])) == 1}


def text_bounds(document, index, rows):
    """Confirm the column gutter using glyph extents, not nominal font sizes."""
    boxes = {}
    try:
        with closing(document.get_page(index)) as page, closing(page.get_textpage()) as textpage:
            for obj in page.get_objects([raw.FPDF_PAGEOBJ_TEXT], max_depth=8, textpage=textpage):
                value = obj.extract().strip()
                # PDFium reports a discretionary end-of-line hyphen as U+0002
                # in some OCR layers. Only normalize the geometry lookup key.
                if value.endswith('\x02'):
                    value = value[:-1] + '-'
                boxes.setdefault(value, []).append(_bounds(obj))
    except (pdf.PdfiumError, ValueError):
        return {}
    result = {}
    for row in rows:
        options = [rect for rect in boxes.get(row['text'], [])
                   if abs(rect[0] - row['x']) < 5 and rect[1] - 5 <= row['y'] <= rect[3] + 5]
        if len(options) == 1:
            result[row['start']] = options[0]
    return result


def page_images(document, index, writer, offset, text, rows, *, legacy, preserve_text=False):
    """Use page and text geometry in the same unrotated coordinate space."""
    with closing(document.get_page(index)) as page:
        if page.get_rotation():
            return text, rows
        bbox = page.get_bbox()
        if not all(math.isfinite(value) for value in bbox) or _area(bbox) <= 0:
            return text, rows
        regions = _regions(page, bbox, rows, first_page=index == 0)
        if not regions:
            if any(CAPTION.match(row['text']) for row in rows) and any(
                    _area(_intersection(_bounds(obj), bbox)) >= .80*_area(bbox)
                    for obj in page.get_objects([raw.FPDF_PAGEOBJ_IMAGE], max_depth=2)):
                if hasattr(writer, 'uncertain_pages'):
                    writer.uncertain_pages.append(index+1)
            return text, rows
        written = []
        for box, vector in regions:
            x0, y0, x1, y1 = box
            below = [r for r in rows if r['y'] <= y0 + 1 and r['x'] < x1 + 4]
            caption = next((r['text'] for r in below if CAPTION.match(r['text'])
                            and 0 <= y0 - r['y'] <= 2.7 * r['size'] and r['x'] >= x0 - 48), '')
            following = min(below, key=lambda r: (-r['y'], r['x']), default=None)
            at = text.rfind('\n', 0, following['start']) + 1 if following else len(text)
            if index == 0 and _area(box) >= .80*_area(bbox):
                at = 0
            scale = min(2., MAX_SIDE / max(x1-x0, y1-y0))
            crop = (x0-bbox[0], y0-bbox[1], bbox[2]-x1, bbox[3]-y1)
            with closing(page.render(scale=scale, crop=crop, may_draw_forms=False, draw_annots=False)) as bitmap:
                image = bitmap.to_pil()
                lo, hi = image.convert('L').resize((48, 48)).getextrema()
                if hi-lo >= 20 and writer.add(image, offset + at, caption, photo=not vector):
                    written.append((box, vector))
        if not legacy and not preserve_text and any(vector for _, vector in written):
            # Captions and body text stay in the narration. In a vector figure
            # only text with a reliable full-object match is display-only.
            removed = _inside_rows(page, [box for box, vector in written if vector], rows)
            edits = [(r['start'], r['end'], '', None) for r in rows if r['start'] in removed]
            if edits:
                for image in writer.images[-len(written):]:
                    local = image['offset'] - offset
                    image['offset'] -= sum(max(0, min(local, end)-start) for start, end, _, _ in edits)
                text, rows = _edit_rows(text, rows, edits, removed)
        return text, rows
