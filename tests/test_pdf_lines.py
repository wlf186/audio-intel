from collections import Counter
from types import SimpleNamespace

import pytest

from audio_intel.audiobook import marked_text, OmittedRanges
from audio_intel.document_narration import chunks_for, finish_analysis, NarrationOptions
from audio_intel.document_pdf import analyze
from audio_intel.document_pdf_lines import normalize, pair_columns
from audio_intel.tts_text import split_text

PAGE = SimpleNamespace(rotation=0, mediabox=SimpleNamespace(width=400, left=0))


def layout(lines):
    text = ''
    rows = []
    for value, x, y, size in lines:
        for i, char in enumerate(value):
            if not char.isspace():
                rows.append(dict(text=char, start=len(text), end=len(text)+1, font='test',
                                 size=size, x=x+i*size, y=y, height=600, bottom=0))
            text += char
        text += '\n'
    return text, rows


def parse(text, rows, titles=()):
    doc = dict(text=text, text_hash='sample', source_format='pdf', version=9,
               headings=[dict(title=t, offset=0, level=1, basis='toc') for t in titles],
               page_offsets=[0], warnings=[])
    analyze(doc, [rows], modern=True)
    finish_analysis(doc)
    return doc


def chunks(doc, **options):
    return chunks_for(doc, dict(start=0, end=len(doc['text'])), NarrationOptions(**options), split_text)


def test_split_heading_unique_complete_line_and_cues():
    text, rows = layout([('说明出现在正文。', 40, 550, 10), ('说明', 40, 510, 21),
                         ('新的正文。', 40, 480, 10)])
    doc = parse(text, rows, ['说明'])
    assert doc['headings'][0]['offset'] == text.rindex('说明')
    plan = chunks(doc)
    assert [c['text'] for c in plan] == text.splitlines()
    assert [c['pause_before_ms'] for c in plan] == [0, 700, 350]
    assert all(c['pause_before_ms'] in (0, 180) for c in chunks(doc, natural_pauses=False))


@pytest.mark.parametrize('labels', [
    ['01', '02', '03'], ['2001 年', '2001 年', '2002 年 5 月'], ['8', '8‒9', '9'],
])
def test_detached_column_repeated_labels_and_continuation(labels):
    lines = [(v, 40, 480-i*50, 8) for i, v in enumerate(labels)]
    lines += [('列表', 40, 550, 22), ('第一条', 130, 480, 10), ('续行。', 130, 465, 10),
              ('第二条。', 130, 430, 10), ('第三条。', 130, 380, 10)]
    original, raw = layout(lines)
    text, rows, toc, warning = pair_columns(original, raw, PAGE, True)
    assert not toc and not warning
    assert Counter(''.join(text.split())) == Counter(''.join(original.split()))
    assert all(text[r['start']:r['end']] == r['text'] for r in rows)
    assert [c['text'] for c in chunks(parse(text, rows, ['列表']))] == [
        '列表', labels[0]+' 第一条续行。', labels[1]+' 第二条。', labels[2]+' 第三条。']


def test_toc_digits_only_skipped_when_verified():
    text, rows = layout([(str(i+3), 360, 490-i*20, 9) for i in range(6)]
                        + [('⽬录', 40, 540, 21)]
                        + [(f'第{i}章', 40, 490-i*20, 10) for i in range(6)])
    text, rows, toc, warning = pair_columns(text, rows, PAGE, False)
    assert toc and not warning
    doc = parse(text.replace('⽬', '目'), rows, ['目录'])
    assert [c['text'] for c in chunks(doc)] == ['目录']+[f'第{i}章' for i in range(6)]
    assert [c['text'] for c in chunks(doc, skip_enabled=False)] == doc['text'].splitlines()


def test_uncertain_column_does_not_change_text():
    text, rows = layout([(v, 40, 480-i*30, 8) for i,v in enumerate(['01', '03', '04'])]
                        + [('示例', 120, 480-i*30, 10) for i in range(3)])
    assert pair_columns(text, rows, PAGE, False) == (text, rows, False, True)
    assert pair_columns(text, rows[1:], PAGE, False) is None


def test_normalization_and_multiline_title():
    assert normalize('成⻓ ⻢车 ⻆ x² ① ⻓') == '成长 马车 ⻆ x² ① ⻓'
    text, rows = layout([('01 用戶', 40, 510, 20), ('的选择', 40, 480, 20), ('正文示例。', 40, 430, 10)])
    doc = parse(text, rows, ['01 用户的选择'])
    assert chunks(doc)[0]['text'] == '01 用戶的选择'
    assert doc['headings'][0]['line_end'] == text.index('\n正文')


def test_html_honors_verified_break_with_and_without_audio():
    text = '这是很长的段落'*6+'\n新段落'
    start = text.index('新')
    for times in [[], [(0, 24), (30, 60)]]:
        html = marked_text(text, 0, text.splitlines(), times, 24, OmittedRanges([]),
                           reflow=True, breaks={start})
        assert '\n' in html and html.count('data-at=') == len(times)


def test_part_prefix_and_final_sources_follow_skip_preferences():
    first = ('开头文字。'*40)+'\n'
    text, rows = layout([('第 二 部 分', 40, 520, 9), ('新章节', 40, 465, 20),
                         ('独立题句。', 40, 430, 12)])
    sources, raw = layout([('出处与说明', 40, 550, 20)]
                          + [(f'{n}‒{n+1}', 40, 490-n*25, 8) for n in range(6)]
                          + [(f'来源第{n}条', 110, 490-n*25, 10) for n in range(6)])
    sources, paired, _, _ = pair_columns(sources, raw, PAGE, False)
    offsets = [0, len(first), len(first+text)]
    doc = dict(text=first+text+sources, text_hash='test', version=9, source_format='pdf',
               page_offsets=offsets, warnings=[], headings=[
                   dict(offset=offset, basis='toc', level=1, title=title)
                   for offset, title in zip(offsets[1:], ['新章节', '出处与说明'])])
    analyze(doc, [[], rows, paired], modern=True)
    finish_analysis(doc)
    assert doc['headings'][0]['offset'] == offsets[1]
    assert doc['headings'][0]['title_offset'] == offsets[1]+text.index('新章节')
    assert [c['text'] for c in chunks(doc)][-3:] == text.splitlines()
    assert [c['text'] for c in chunks(doc, skip_kinds=[])][-6:] == sources.splitlines()[1:]


def test_v8_v9_snapshot_and_v10_reanalysis(tmp_path):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    from audio_intel.document_text import extract
    from audio_intel.document_narration import preview, options_for

    writer = PdfWriter()
    page = writer.add_blank_page(400, 600)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
    stream = DecodedStreamObject()
    lines = [(40, 500-n*28, f'0{n+1}') for n in range(3)]
    lines.extend([(40, 560, 'Notes'), (100, 500, 'One'), (100, 472, 'Two'), (100, 444, 'Three')])
    stream.set_data(' '.join(f'BT /F1 12 Tf {x} {y} Td ({v}) Tj ET' for x,y,v in lines).encode())
    page[NameObject('/Contents')] = writer._add_object(stream)
    source = tmp_path/'list.pdf'
    writer.write(source)
    old = extract(source, 1000, 10000, pdf_v8=True)
    prior = extract(source, 1000, 10000, pdf_v9=True)
    assert prior['version'] == 9 and preview(prior, 'auto', 1000, 100, None)['analysis_stale']
    new = extract(source, 1000, 10000)
    assert old['version'] == 8 and old['text'].startswith('01\n02\n03\n')
    assert new['version'] == 10 and new['text'].startswith('Notes\n01 One\n02 Two\n03 Three')
    assert preview(old, 'auto', 1000, 100, None)['analysis_stale']
    assert not preview(new, 'auto', 1000, 100, None)['analysis_stale']
    with pytest.raises(LookupError):
        options_for(new, NarrationOptions(analysis_revision=old['analysis_revision']))
