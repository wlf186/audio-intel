"""Generated documents and geometry for detached labels in PDF v10."""
from io import BytesIO
from types import SimpleNamespace

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.annotations import Link
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from audio_intel.document_narration import NarrationOptions, chunks_for, finish_analysis
from audio_intel.document_pdf import analyze, page_text
from audio_intel.document_pdf_lines import pair_columns, pair_columns_v10
from audio_intel.document_text import extract
from audio_intel.tts_text import split_text

PAGE = SimpleNamespace(rotation=0, mediabox=SimpleNamespace(width=400, left=0))


def layout(lines):
    text, rows = '', []
    for value, x, y in lines:
        for i, char in enumerate(value):
            if not char.isspace():
                rows.append(dict(text=char, start=len(text), end=len(text)+1, font='test',
                                 x=x+i*8, y=y, size=10, bottom=0, height=600))
            text += char
        text += '\n'
    return text, rows


@pytest.mark.parametrize('rise', [2, 3.5])
def test_detached_dates_keep_raised_reference_geometry(rise):
    labels = ['2000 年', '2000 年', '2001 年 5 月']
    lines = [(v, 40, 480-i*40) for i, v in enumerate(labels)]
    lines += [('年表', 40, 520), ('第一件事', 120, 480), ('补充〔1〕', 120, 465),
              ('第二件事〔2〕', 120, 440), ('第三件事', 120, 400)]
    text, rows = layout(lines)
    for row in rows:
        if row['x'] >= 120 and row['text'] in '〔12〕':
            row.update(y=row['y']+rise, size=7)
    assert pair_columns(text, rows, PAGE, False) is None
    result, mapped, toc, warning = pair_columns_v10(text, rows, PAGE, False, reader=None, index=0)
    assert not warning and not toc
    assert result.splitlines() == ['年表', '2000 年 第一件事', '补充〔1〕', '2000 年 第二件事〔2〕', '2001 年 5 月 第三件事']
    assert [row['y'] for row in mapped if row['text'] == '〔'] == [465+rise, 440+rise]
    assert all(result[r['start']:r['end']] == r['text'] for r in mapped)


@pytest.mark.parametrize('gap', [False, True])
def test_mixed_source_labels_and_ordinary_numbers_are_independent(gap):
    labels = ['〔8〕', '〔9〕', '〔10〕', '01', '02', '03']
    lines = [(v, 40, 480-i*30) for i, v in enumerate(labels)]
    lines += [('出处', 40, 520)] + [(f'第{i}项', 90, 480-i*30) for i in range(6)]
    text, rows = layout(lines)
    if gap:
        # No unique body opposite note 9. The second block remains unambiguous.
        for row in rows:
            if row['x'] >= 90 and row['y'] == 450:
                row['y'] = 455
    result, mapped, toc, warning = pair_columns_v10(text, rows, PAGE, False, reader=None, index=0)
    assert not toc and warning is gap
    if gap:
        assert result.startswith('〔8〕\n〔9〕\n〔10〕\n')
    else:
        assert result.startswith('出处\n〔8〕 第0项\n〔9〕 第1项\n〔10〕 第2项\n')
    assert result.endswith('01 第3项\n02 第4项\n03 第5项\n')
    assert sum(bool(r.get('source_label')) for r in mapped) == (0 if gap else 3)
    assert not any(r.get('locator') for r in mapped)


def navigation_pdf(mismatch=False):
    writer = PdfWriter()
    for _ in range(12):
        writer.add_blank_page(400, 600)
    page = writer.pages[-1]
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
    stream = DecodedStreamObject()
    lines = [(345, 490-i*30, v) for i, v in enumerate(['10', '3', '7'])]
    lines += [(40, 530, 'Reading guide'), (40, 490, 'Stage 1'), (40, 460, 'Stage 2'), (40, 430, 'Stage 3')]
    stream.set_data(' '.join(f'BT /F1 12 Tf {x} {y} Td ({v}) Tj ET' for x, y, v in lines).encode())
    page[NameObject('/Contents')] = writer._add_object(stream)
    for i, target in enumerate([10, 4 if mismatch else 3, 7]):
        y = 490-i*30
        writer.add_annotation(page, Link(rect=(40, y-1, 375, y+15), target_page_index=target-1))
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


@pytest.mark.parametrize('mismatch', [False, True])
def test_unordered_locators_need_consistent_link_targets(mismatch):
    reader = PdfReader(BytesIO(navigation_pdf(mismatch)))
    page = reader.pages[-1]
    text, rows = page_text(page)
    assert pair_columns(text, rows, page, False) is None
    # Split one locator into the individual glyphs emitted by some PDF fonts.
    first = rows.pop(0)
    rows[:0] = [dict(first, text='1', end=1), dict(first, text='0', start=1, x=352)]
    value, mapped, toc, warning = pair_columns_v10(text, rows, page, False, reader=reader, index=11)
    assert not toc and warning is mismatch
    if mismatch:
        assert value == text and mapped == rows
        return
    assert value.splitlines() == ['Reading guide', 'Stage 1 10', 'Stage 2 3', 'Stage 3 7']
    doc = dict(text=value, text_hash='test', source_format='pdf', version=10,
               headings=[], page_offsets=[0], warnings=[])
    analyze(doc, [mapped], modern=True)
    finish_analysis(doc)
    assert [value[a['start']:a['end']] for a in doc['annotations']] == ['10', '3', '7']
    for enabled in (True, False):
        plan = chunks_for(doc, dict(start=0, end=len(value)), NarrationOptions(skip_enabled=enabled), split_text)
        assert [c['text'] for c in plan] == (['Reading guide', 'Stage 1', 'Stage 2', 'Stage 3']
                                              if enabled else value.splitlines())


def test_navigation_pdf_versioned_extraction_and_warning(tmp_path):
    path = tmp_path / 'guide.pdf'
    path.write_bytes(navigation_pdf())
    old = extract(path, 1000, 10000, pdf_v9=True)
    current = extract(path, 1000, 10000)
    assert old['version'] == 9 and old['text'].strip().startswith('10\n3\n7\n')
    assert current['version'] == 10
    assert current['text'].strip() == 'Reading guide\nStage 1 10\nStage 2 3\nStage 3 7'
    assert sum(a['kind'] == 'toc_locator' for a in current['annotations']) == 3
    path.write_bytes(navigation_pdf(mismatch=True))
    unresolved = extract(path, 1000, 10000)
    assert unresolved['text'] == old['text']
    assert not any(a['kind'] == 'toc_locator' for a in unresolved['annotations'])
    assert any(w.startswith('Page 12: uncertain list layout') for w in unresolved['warnings'])
