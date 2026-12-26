"""Place and rasterize independently bounded illustrations from PDF pages."""
from __future__ import annotations

from collections import defaultdict
from contextlib import closing
from ctypes import c_float
from difflib import SequenceMatcher
from itertools import islice
import math
import re

import pypdfium2 as pdf
from pypdfium2 import raw

from .document_images import MAX_SIDE
from .document_pdf import _baseline_groups, _edit_rows
from .document_pdf_structure import title_key

CAPTION = re.compile(r'^\s*(?:[图圖]\s*\d|fig(?:ure)?\.?\s+(?:\d|[IVXLCDM]+[.\-–]|[A-Z]-))', re.I)
SCAN_CAPTION = re.compile(r'^f[i1l][glc][ul][r][a-z]?\d', re.I)
CHART_LABEL = re.compile(r'^\d{4}[-/.]\d\d[-/.]\d\d\s+\S.+[（(][A-Z.]{1,8}[）)]')
OBJECT_TYPES = [raw.FPDF_PAGEOBJ_IMAGE, raw.FPDF_PAGEOBJ_FORM, raw.FPDF_PAGEOBJ_PATH]
MAX_OBJECTS = 5000
BODY_MARKER = re.compile(r'(?im)^\s*(?:abstract\b|keywords?\b|doi\b|introduction\b|references\b|'
                         r'contents\s*$|摘\s*要|关键词|引言|目\s*录\s*$|表\s*\d|table\s+\d)')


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


def _cover_page(page, bbox) -> bool:
    """Check the actual title sheet, independent of the canonical text reflow."""
    if (page.get_rotation() or not all(math.isfinite(x) for x in bbox)
            or not 0 < bbox[2] - bbox[0] <= bbox[3] - bbox[1]):
        return False
    # A smaller vector figure can cause _regions to retain an entire page for
    # readability. Only graphics that actually span the sheet are candidates.
    objects = page.get_objects([raw.FPDF_PAGEOBJ_IMAGE, raw.FPDF_PAGEOBJ_PATH], max_depth=8)
    if not any(_area(_intersection(_bounds(obj), bbox)) >= .80*_area(bbox)
               for obj in islice(objects, MAX_OBJECTS)):
        return False
    with closing(page.get_textpage()) as textpage:
        if textpage.count_chars() > 900:
            return False
        text = textpage.get_text_bounded()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return (len(lines) <= 18 and len(''.join(text.split())) <= 360 and not BODY_MARKER.search(text)
            and all(len(line) <= 90 and not CAPTION.match(line) for line in lines))


def _render(page, bbox, box):
    x0, y0, x1, y1 = box
    scale = min(2., MAX_SIDE / max(x1-x0, y1-y0))
    crop = (x0-bbox[0], y0-bbox[1], bbox[2]-x1, bbox[3]-y1)
    return page.render(scale=scale, crop=crop, may_draw_forms=False, draw_annots=False)


def _visible(image) -> bool:
    lo, hi = image.convert('L').resize((48, 48)).getextrema()
    return hi-lo >= 20


def historical_cover(path):
    """Recover only the first physical sheet, using the original rasterization."""
    from .document_images import encode_image
    with pdf.PdfDocument(path) as document, closing(document.get_page(0)) as page:
        bbox = page.get_bbox()
        if len(document) < 2 or not _cover_page(page, bbox):
            return None
        regions, _ = _regions(page, bbox, [], first_page=True)
        for box, vector in regions:
            if not vector and _area(box) >= .80 * _area(bbox):
                with closing(_render(page, bbox, box)) as bitmap:
                    image = bitmap.to_pil()
                    if _visible(image):
                        return encode_image(image, True)
    return None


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


def _is_decoration(obj: pdf.PdfObject) -> bool:
    """Exclude axis-aligned rules and rectangular panels, regardless of stroke width."""
    count = raw.FPDFPath_CountSegments(obj)
    if count > 5:
        return False
    x, y = c_float(), c_float()
    previous = None
    for index in range(count):
        segment = raw.FPDFPath_GetPathSegment(obj, index)
        if not segment or not raw.FPDFPathSegment_GetPoint(segment, x, y):
            return True
        kind = raw.FPDFPathSegment_GetType(segment)
        if kind == raw.FPDF_SEGMENT_BEZIERTO:
            return False
        if kind == raw.FPDF_SEGMENT_LINETO and previous and previous[0] != x.value and previous[1] != y.value:
            return False
        previous = x.value, y.value
    return True


def _drawing_bands(page, bbox: tuple, text: str, rows: list[dict], paths: list[tuple]) -> tuple[list, bool]:
    """Recover isolated drawings on title sheets, including single compound paths.

    Measure whitespace between actual baselines. A single title or quotation
    may be drawn with dozens of character-sized objects.
    """
    x0, y0, x1, y1 = bbox
    width, height = x1-x0, y1-y0
    body = [r for r in rows if y0+.08*height < r['y'] < y1-.06*height]
    lines = _baseline_groups(body)
    gaps = [(a, b) for a, b in zip(lines, lines[1:]) if a[0]['y']-b[0]['y'] >= .15*height]
    result = []
    uncertain = False
    for upper, lower in gaps:
        band = [b for b in paths if lower[0]['y'] < b[1] <= b[3] < upper[0]['y']]
        if not band:
            continue
        left, bottom, right, top = _union(band)
        if right-left < .20*width or top-bottom < .07*height:
            continue
        box = _intersection((left-4, bottom-4, right+4, top+4), bbox)
        anchor = text.rfind('\n', 0, lower[0]['start'])+1
        end = text.find('\n', anchor)
        label = text[anchor:end if end >= 0 else len(text)].strip()
        if (max(r['end'] for r in upper) > anchor or
                (upper[0]['size'] < 1.25*lower[0]['size'] and not CAPTION.match(label))):
            uncertain = True
            continue
        # Verify the padded crop independently. A text box must never
        # replace the original prose or make the same words appear twice.
        with closing(page.get_textpage()) as glyphs:
            if glyphs.get_text_bounded(*box).strip():
                uncertain = True
                continue
        result.append((box, anchor, label if CAPTION.match(label) else ''))
    return result, uncertain


def page_has_scan(document, index):
    with closing(document[index]) as page:
        if not any(min(obj.get_px_size()) >= 24
                   for obj in islice(page.get_objects([raw.FPDF_PAGEOBJ_IMAGE], max_depth=4), MAX_OBJECTS)):
            return False
        scale = min(.25, 240 / max(1, *page.get_size()))
        with closing(page.render(scale=scale, may_draw_forms=False, draw_annots=False)) as bitmap:
            sample = bitmap.to_pil().convert('L')
            histogram = sample.histogram()
            return sum(histogram[:150]) >= max(7, sum(histogram) * .006)


def _scan_photos(page, bbox, scan, rows):
    """Find substantial contiguous color regions in the text-free parts of a scan."""
    from PIL import Image

    if len(rows) < 8:
        return []
    with closing(page.render(scale=.45, may_draw_forms=False, draw_annots=False)) as bitmap:
        image = bitmap.to_pil().convert('RGB').resize((60, 80), Image.Resampling.BOX)
    x0, y0, x1, y1 = bbox
    dx, dy = (x1-x0)/60, (y1-y0)/80
    colored = set()
    for y in range(4, 76):
        for x in range(60):
            channels = image.getpixel((x, y))
            if (max(channels) - min(channels) >= 22 and min(channels) < 206
                    or max(channels) < 205):
                colored.add((x, y))
    photos = []
    while colored:
        pending = [colored.pop()]
        component = []
        while pending:
            x, y = pending.pop()
            component.append((x, y))
            for neighbor in ((x-1, y), (x+1, y), (x, y-1), (x, y+1)):
                if neighbor in colored:
                    colored.remove(neighbor)
                    pending.append(neighbor)
        if len(component) < 105:
            continue
        left, right = min(x for x, _ in component), max(x for x, _ in component)+1
        top, bottom = min(y for _, y in component), max(y for _, y in component)+1
        if right-left < 13 or bottom-top < 8 or len(component) < .40*(right-left)*(bottom-top):
            continue
        box = _intersection((x0+left*dx, y1-bottom*dy, x0+right*dx, y1-top*dy), scan)
        if _area(box) >= .43 * _area(bbox):
            continue
        inside = sum(len(row['text']) for row in rows
                     if box[0]-4 <= row['x'] < box[2] and box[1] <= row['y'] <= box[3])
        if inside:
            continue
        # Verify the crop against glyph boxes, including lines starting outside it.
        with closing(page.get_textpage()) as glyphs:
            if glyphs.get_text_bounded(*box).strip():
                continue
        photos.append((box, False))
    return photos


def _regions(page, bbox, rows, *, first_page=False, legacy_order=False, v10=False):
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
    outlines = [obj for obj in objects if obj.type == raw.FPDF_PAGEOBJ_PATH and obj.level == 0]
    paths = [_intersection(_bounds(obj), bbox) for obj in outlines]
    artwork = _artwork_regions(bbox, rows, paths, scanned, first_page=first_page)
    unplaced = []
    if v10 and paths and not (scanned or images or figures):
        # Use the same bounded object walk for the established figure checks
        # and the fallback for sparser drawings. Keep full-page cover detection.
        if not (first_page and artwork and artwork[0][0] == bbox):
            unplaced = [box for box, obj in zip(paths, outlines) if _area(box) and not _is_decoration(obj)]
            if not unplaced:
                artwork = []
    figures.extend(artwork)
    if scanned and not figures and not legacy_order:
        figures.extend(_scan_photos(page, bbox, max(scanned, key=_area), rows))
    regions = []
    for box, vector in sorted(figures, key=lambda item: (not item[1], -_area(item[0]))):
        if not any(_area(_intersection(box, other)) >= .9 * min(_area(box), _area(other)) for other, _ in regions):
            regions.append((box, vector))
    return sorted(regions, key=lambda item: (-item[0][3], item[0][0])), unplaced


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


def _scan_text_bounds(tokens, row):
    """Match a pypdf run that PDFium may expose as several OCR objects."""
    key = ''.join(row['text'].split())
    matches = []
    for index, (_, box) in enumerate(tokens):
        if abs(box[0]-row['x']) > 4 or not box[1]-5 <= row['y'] <= box[3]+5:
            continue
        consumed = 0
        boxes = []
        for value, bounds in islice(tokens, index, None):
            if (not bounds[1]-5 <= row['y'] <= bounds[3]+5 or
                    not key.startswith(value, consumed)):
                break
            boxes.append(bounds)
            consumed += len(value)
            if consumed == len(key):
                matches.append(_union(boxes))
                break
    if len(matches) == 1:
        return matches[0]
    return None


def _contains_text(region, bounds):
    left, bottom, right, top = bounds
    # An invisible OCR glyph can have advance width without a painted height.
    bounds = (left, bottom, right, max(bottom+.01, top))
    return _area(bounds) and _area(_intersection(bounds, region)) >= .98*_area(bounds)


def _scan_captions(rows, box):
    x0, y0, x1, y1 = box
    lines = _baseline_groups([r for r in rows if x0-5 <= r['x'] < x1 and y0-2 <= r['y'] <= y1])
    found = set()
    for index, group in enumerate(lines):
        for first in group:
            label = first['text']
            rest = ' '.join(row['text'] for row in group if row['x'] >= first['x'])
            if not (CAPTION.match(rest) or label.casefold().rstrip('.') == 'figure' or
                    SCAN_CAPTION.match(title_key(rest))):
                continue
            x, y = first['x'], first['y']
            step = 1.85 * max(8, first['size'])
            for lower in lines[index+1:]:
                if y - lower[0]['y'] > step or first['y'] - lower[0]['y'] > 8*step:
                    break
                follow = next((r for r in lower if x-14 <= r['x'] and
                               (r['x'] <= x+38 or re.match(r'^\(.\)', r['text']))), None)
                if follow is not None:
                    y = follow['y']
            slant = max(3., .55*first['size'])
            found.update(r['start'] for r in rows if x-14 <= r['x'] < x1 and
                         y-slant <= r['y'] <= first['y']+slant)
            break
    return found


def _scan_crop(box, pairs, captions):
    """Keep normal page prose that crosses the padded edge of a segmented scan image."""
    x0, y0, x1, y1 = box
    for row, bounds in pairs:
        if (row['start'] in captions or bounds[0] > x0 + .13*(x1-x0) or
                bounds[2]-bounds[0] < .65*(x1-x0) or len(re.findall(r'[^\W\d_]{2,}', row['text'])) < 8):
            continue
        if 0 < y1-bounds[1] <= 1.8*row['size']:
            y1 = min(y1, bounds[1]-1)
        if 0 < bounds[3]-y0 <= 1.8*row['size']:
            y0 = max(y0, bounds[3]+1)
    return (x0, y0, x1, y1) if y1-y0 >= 15 else box


def _figure_text(page, bbox, rows, regions):
    """Identify the text layer of printed artwork and separately positioned scan images."""
    objects = list(islice(page.get_objects(OBJECT_TYPES, max_depth=2), MAX_OBJECTS+1))
    if len(objects) > MAX_OBJECTS:
        return {}
    raster = [_intersection(_bounds(o), bbox) for o in objects if o.type == raw.FPDF_PAGEOBJ_IMAGE
              and min(o.get_px_size()) >= 12]
    scanned = any(_area(rect) >= .8*_area(bbox) for rect in raster)
    outlines = [_bounds(o) for o in objects if o.type == raw.FPDF_PAGEOBJ_PATH and o.level == 0
                and raw.FPDFPath_CountSegments(o) >= 15]
    if not (scanned or outlines):
        return {}
    with closing(page.get_textpage()) as tp:
        tokens = [(o.extract().strip(), _bounds(o)) for o in
                  islice(page.get_objects([raw.FPDF_PAGEOBJ_TEXT], max_depth=2, textpage=tp), MAX_OBJECTS+1)]
    if len(tokens) > MAX_OBJECTS:
        return {}
    exact_tokens = defaultdict(list)
    flat_tokens = []
    for value, box in tokens:
        if value and _area(box):
            exact_tokens[value].append(box)
            if box[3]-box[1] < .35:
                flat_tokens.append((title_key(value), box))
    scan_tokens = [(''.join(value.split()), box) for value, box in tokens if value] if scanned else []
    height = bbox[3]-bbox[1]
    body = [r for r in rows if bbox[1]+.13*height < r['y'] < bbox[3]-.13*height]
    illustration_page = (len(regions) == 1 and len(body) <= 8
                         and sum(len(r['text']) for r in body) <= 240)
    pairs = []
    for row in rows:
        if not scanned and not bbox[1]+.13*height < row['y'] < bbox[3]-.13*height:
            continue
        exact = [b for b in exact_tokens.get(row['text'], ())
                 if abs(b[0]-row['x']) <= 4 and b[1]-5 <= row['y'] <= b[3]+5]
        if not exact and scanned and (bounds := _scan_text_bounds(scan_tokens, row)) is not None:
            exact = [bounds]
        elif not exact and flat_tokens and len(key := title_key(row['text'])) >= 6:
            # An accessible text layer can corrupt individual letters even
            # while its nearly flat glyph box still uniquely locates the row.
            exact = [b for value,b in flat_tokens
                     if abs(b[0]-row['x']) < 1 and abs(b[1]-row['y']) < 1
                     and SequenceMatcher(None, key, value).ratio() >= .87]
        if len(exact) == 1:
            pairs.append((row, exact[0]))
    result = {}
    for index, (box, form) in enumerate(regions):
        if form:
            continue  # Keep the established Form extraction path below.
        owned = []
        captions_in_image = []
        artwork = []
        isolated_raster = scanned and any(
            _area(rect) < .8*_area(bbox) and _area(_intersection(rect, box)) >= .99*max(_area(box), _area(rect))
            for rect in raster)
        captions = _scan_captions(rows, box) if isolated_raster else set()
        if isolated_raster:
            box = _scan_crop(box, pairs, captions)
        x0, y0, x1, y1 = box
        for row, bounds in pairs:
            if isolated_raster and _contains_text(box, bounds):
                (captions_in_image if row['start'] in captions else owned).append(row)
            elif not scanned and not CAPTION.match(row['text']) and 0 < bounds[3]-bounds[1] < .35 and (
                    (illustration_page or x0-35 <= bounds[0] < x1+35)
                    and bounds[3] >= y0-.24*height and bounds[1] <= y1+.10*height):
                drawing = [b for b in outlines if b[1]-1 <= bounds[1] <= b[3]+1
                           and b[0]-6 <= bounds[0] and bounds[2] <= b[2]+6 and b[3]-b[1] < .12*height]
                if drawing or _area(_intersection(bounds, box)) >= .98*_area(bounds):
                    owned.append(row)
                    artwork.extend(drawing)
        if owned or captions_in_image or box != regions[index][0]:
            if artwork:
                x0,y0,x1,y1 = _union([box,*artwork])
                box = _intersection((x0-2,y0-2,x1+2,y1+2),bbox)
            result[index] = box, owned, captions_in_image
    return result


def page_images(document, index, writer, offset, text, rows, *, legacy, preserve_text=False,
                legacy_figure_text=False, legacy_order=False, v10=False):
    """Use page and text geometry in the same unrotated coordinate space."""
    with closing(document.get_page(index)) as page:
        if page.get_rotation():
            return text, rows
        bbox = page.get_bbox()
        if not all(math.isfinite(value) for value in bbox) or _area(bbox) <= 0:
            return text, rows
        regions, paths = _regions(page, bbox, rows, first_page=index == 0,
                                  legacy_order=legacy or legacy_order, v10=v10)
        if not regions:
            uncertain = False
            if paths:
                drawings, uncertain = _drawing_bands(page, bbox, text, rows, paths)
                for box, anchor, caption in drawings:
                    with closing(_render(page, bbox, box)) as bitmap:
                        image = bitmap.to_pil()
                        if _visible(image):
                            writer.add(image, offset+anchor, caption)
                        else:
                            uncertain = True
            if uncertain or any(CAPTION.match(row['text']) for row in rows) and any(
                    _area(_intersection(_bounds(obj), bbox)) >= .80*_area(bbox)
                    for obj in page.get_objects([raw.FPDF_PAGEOBJ_IMAGE], max_depth=2)):
                if hasattr(writer, 'uncertain_pages'):
                    writer.uncertain_pages.append(index+1)
            return text, rows
        groups = _figure_text(page, bbox, rows, regions)
        written = []
        for position, (box, vector) in enumerate(regions):
            box, owned, baked_captions = groups.get(position, (box, (), ()))
            x0, y0, x1, y1 = box
            below = [r for r in rows if r['y'] <= y0 + 1 and r['x'] < x1 + 4]
            width = bbox[2] - bbox[0]
            localized = not (legacy or legacy_order or owned) and x1-x0 < .49*width
            if localized:
                same_lane = [r for r in below if r['x'] >= x0 - .055*width]
                below = same_lane or [r for r in below if r['y'] < bbox[1] + .11*(bbox[3]-bbox[1])]
            caption_row = next((r for r in below if CAPTION.match(r['text'])
                                and 0 <= y0 - r['y'] <= 2.7 * r['size'] and r['x'] >= x0 - 48), None)
            caption = caption_row['text'] if caption_row else ''
            if not caption and not (legacy or legacy_order):
                # A title printed immediately above a chart can be split
                # into many PDF text objects. Use the complete visible line.
                for row in rows:
                    if not (0 < row['y'] - y1 < 2.3 * row['size'] and x0-5 <= row['x'] <= x1):
                        continue
                    start = text.rfind('\n', 0, row['start'])+1
                    end = text.find('\n', row['end'])
                    label = text[start:] if end < 0 else text[start:end]
                    if CHART_LABEL.match(label.strip()):
                        caption = label.strip()
                        break
            following = min(below, key=lambda r: (-r['y'], r['x']), default=None)
            at = text.rfind('\n', 0, following['start']) + 1 if following else len(text)
            if owned:
                at = min(at, min(r['start'] for r in owned))
                # An illustration page may store its physically lower footer
                # first in the PDF content stream. Anchor the picture before it.
                owned_starts = {r['start'] for r in owned}
                margin = bbox[1] + .13*(bbox[3]-bbox[1])
                if all(r['start'] in owned_starts or r['y'] < margin for r in rows):
                    at = min(at, *(r['start'] for r in rows))
                at = text.rfind('\n', 0, at)+1
                if not caption and not any('\ufffd' in r['text'] for r in owned):
                    caption = ' '.join(r['text'] for r in sorted(owned, key=lambda r: r['start']))
            if index == 0 and _area(box) >= .80*_area(bbox):
                at = 0
            if not (legacy or legacy_order):
                # Figure and following caption form one unit. Prefer the
                # caption's exact paragraph start over unrelated sidebar text.
                if caption_row:
                    at = min(at, text.rfind('\n', 0, caption_row['start']) + 1)
                elif following is None:
                    at = len(text.rstrip('\n'))
            with closing(_render(page, bbox, box)) as bitmap:
                image = bitmap.to_pil()
                if _visible(image) and writer.add(image, offset + at, caption, photo=not vector):
                    written.append((writer.images[-1], box, vector, owned, baked_captions))
                    # Keep the original offset for chapter files. Only a whole
                    # book promotes this exact placement above its title.
                    if (index == 0 and not vector and _area(box) >= .80*_area(bbox)
                            and len(document) > 1 and _cover_page(page, bbox)):
                        writer.cover = writer.images[-1]
        removed = set()
        if not legacy and not preserve_text and any(vector for _,_,vector,_,_ in written):
            # Captions and body text stay in the narration. In a vector figure
            # only text with a reliable full-object match is display-only.
            removed = _inside_rows(page, [box for _,box,vector,_,_ in written if vector], rows)
        if not legacy and not preserve_text and not legacy_figure_text:
            removed.update(r['start'] for _,_,_,owned,_ in written for r in owned)
        edits = [(r['start'], r['end'], '', None) for r in rows if r['start'] in removed]
        def mapped(at):
            return offset + at - sum(max(0, min(at, end)-start) for start,end,_,_ in edits)
        for image,_,_,owned,baked_captions in written:
            image['offset'] = mapped(image['offset']-offset)
            hidden = sorted({(mapped(r['start']), mapped(r['end'])) for r in (*owned,*baked_captions)
                             if r['start'] not in removed})
            if hidden:
                image['text_ranges'] = hidden
        if edits:
            text, rows = _edit_rows(text, rows, edits, removed)
        return text, rows
