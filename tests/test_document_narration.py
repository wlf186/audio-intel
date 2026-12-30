from __future__ import annotations

import hashlib
import json

import pytest

from audio_intel.document_narration import (NarrationOptions, annotation, chunks_for,
    finish_analysis, options_for, preview, skipped_ranges, spoken_slice)
from audio_intel.tts_text import split_text


def document(text, **extra):
    value = {'text': text, 'text_hash': hashlib.sha256(text.encode()).hexdigest(), 'version': 3,
             'headings': [], **extra}
    finish_analysis(value)
    return value


def test_numeric_citations_need_evidence_and_unclassified_source_entries_stay_spoken():
    text = '收入 2026 元，增长 85%，数组 a[1]，区间 [11]。正文。[11]\n\n[11] Author. Book.\n[12] Another book.'
    d = document(text)
    ranges = skipped_ranges(d, NarrationOptions())
    assert [text[a:b] for a,b in ranges] == ['[11]']
    clean = spoken_slice(text, 0, len(text), ranges, reflow=False)
    assert 'a[1]' in clean and '区间 [11]' in clean and '[11] Author' in clean
    assert '2026' in clean and '85%' in clean


def test_explicit_note_and_unicode_override():
    text = '🙂正文[^a]。\n\n[^a]: 注释 85 元。\n\n尾声。'
    d = document(text)
    assert {a['kind'] for a in d['annotations']} == {'note_reference', 'note_body'}
    marker = next(a for a in d['annotations'] if a['kind'] == 'note_reference')
    options = NarrationOptions(analysis_revision=d['analysis_revision'], overrides=[{**{k:marker[k] for k in ('start','end')}, 'action':'speak'}])
    assert '[^a]' in spoken_slice(text,0,len(text),skipped_ranges(d,options),reflow=False)
    assert '注释' not in spoken_slice(text,0,len(text),skipped_ranges(d,options),reflow=False)
    with pytest.raises(ValueError):
        NarrationOptions(overrides=[{'start':1,'end':3,'action':'skip'}])
    with pytest.raises(ValueError):
        NarrationOptions(analysis_revision='x',overrides=[{'start':1,'end':3,'action':'skip'},{'start':2,'end':4,'action':'speak'}])
    with pytest.raises(LookupError):
        options_for(d,NarrationOptions(analysis_revision='stale'))
    with pytest.raises(ValueError):
        options_for(d,NarrationOptions(analysis_revision=d['analysis_revision'],overrides=[{'start':0,'end':len(text)+1,'action':'skip'}]))


def test_pauses_and_cross_page_continuation():
    text = '第一段。\n\n我认为，最\n85\n\n聪明的人可以讲清楚。\n\n第二章\n正文。'
    page = text.index('85');chapter=text.index('第二章')
    d=document(text, source_format='pdf', annotations=[annotation(page,page+2,'page_number','test')],
               boundaries=[{'offset':text.index('我认为'),'kind':'paragraph'}],
               headings=[{'offset':chapter,'title':'第二章','level':1,'basis':'heading'}])
    chunks=chunks_for(d,{'start':0,'end':len(text)},NarrationOptions(),split_text)
    assert [c['pause_before_ms'] for c in chunks] == [0,350,700,350]
    assert '最聪明的人' in chunks[1]['text'] and '85' not in chunks[1]['text']
    off=chunks_for(d,{'start':0,'end':len(text)},NarrationOptions(natural_pauses=False),split_text)
    assert len(off)==1


def test_preview_ids_stable_options_revision_changes_and_empty_sections():
    text='[^x]: only a note'
    d=document(text)
    first=preview(d,'auto',1000,2000)
    second=preview(d,'auto',1000,2000,NarrationOptions(skip_enabled=False))
    assert first['sections'][0]['id']==second['sections'][0]['id']
    assert first['preview_revision']!=second['preview_revision']
    assert not first['sections'][0]['speakable'] and second['sections'][0]['speakable']
    old={k:v for k,v in d.items() if k not in {'narration_version','analysis_revision'}}
    assert preview(old,'auto',1000,2000)['analysis_required']
    with pytest.raises(ValueError):options_for(old,NarrationOptions())


def test_skipped_ranges_union_and_override_precedence():
    d=document('0123456789',annotations=[annotation(1,7,'note_body','test'),annotation(2,4,'note_reference','test')])
    o=NarrationOptions(analysis_revision=d['analysis_revision'],overrides=[{'start':3,'end':5,'action':'speak'},{'start':8,'end':9,'action':'skip'}])
    assert skipped_ranges(d,o)==[(1,3),(5,7),(8,9)]
    assert spoken_slice(d['text'],0,10,skipped_ranges(d,o),reflow=False)=='03479'


def test_markdown_footnotes_remain_in_preview(tmp_path):
    from audio_intel.document_text import extract
    path=tmp_path/'notes.md'
    path.write_text('正文[^a]。\n\n[^a]: 保留可见的脚注\n    第二行。\n\n结尾。',encoding='utf-8')
    d=extract(path,10000,10000)
    assert '保留可见的脚注 第二行。' in d['text']
    assert {a['kind'] for a in d['annotations']} == {'note_body','note_reference'}
    spoken=spoken_slice(d['text'],0,len(d['text']),skipped_ranges(d,NarrationOptions()),reflow=False)
    assert '正文' in spoken and '结尾' in spoken and '脚注' not in spoken


def test_epub_html_semantic_notes():
    from audio_intel.document_text import HtmlText
    parser=HtmlText()
    parser.feed('<p>Text<a epub:type="noteref" href="#n">1</a>.</p><aside epub:type="footnote" id="n"><p>A note.</p></aside>')
    d=document(''.join(parser.parts),annotations=parser.annotations)
    assert [a['kind'] for a in d['annotations']]==['note_reference','note_body']
    assert spoken_slice(d['text'],0,len(d['text']),skipped_ranges(d,NarrationOptions()),reflow=False)=='Text.'


def test_pdf_layout_footer_evidence_does_not_drop_body_numbers():
    from audio_intel.document_pdf import analyze
    pages=[];parts=[];offsets=[];length=0
    for number in range(51,55):
        text=f'正文 85 元。\n{number}\n\n';offsets.append(length);length+=len(text);parts.append(text)
        pages.append([{'start':0,'end':len('正文 85 元。'),'text':'正文 85 元。','x':40,'y':400,'size':12,'height':600,'bottom':0},
                      {'start':len('正文 85 元。\n'),'end':len(text)-2,'text':str(number),'x':300,'y':25,'size':9,'height':600,'bottom':0}])
    d={'text':''.join(parts),'headings':[],'page_offsets':offsets}
    analyze(d,pages)
    assert len(d['annotations'])==4
    clean=spoken_slice(d['text'],0,len(d['text']),skipped_ranges(d,NarrationOptions()),reflow=True)
    assert clean.count('85')==4 and '51' not in clean


def test_docx_native_footnote_is_retained_and_annotated(tmp_path):
    import zipfile
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from audio_intel.document_text import extract
    path=tmp_path/'notes.docx'
    doc=Document();p=doc.add_paragraph('正文价格 85 元')
    ref=OxmlElement('w:footnoteReference');ref.set(qn('w:id'),'1');p.add_run()._r.append(ref)
    doc.add_paragraph('尾声。');doc.save(path)
    with zipfile.ZipFile(path,'a') as archive:
        archive.writestr('word/footnotes.xml','<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:footnote w:id="1"><w:p><w:r><w:t>脚注文字，不朗读。</w:t></w:r></w:p></w:footnote></w:footnotes>')
    d=extract(path,10000,1000000)
    assert '脚注文字' in d['text'] and len(d['annotations'])==2
    clean=spoken_slice(d['text'],0,len(d['text']),skipped_ranges(d,NarrationOptions()),reflow=False)
    assert '脚注文字' not in clean and '正文价格 85 元' in clean and '尾声' in clean


def test_pdf_note_does_not_break_a_cross_page_sentence():
    from audio_intel.document_pdf import analyze
    first='开头。\n继续说明。\n我认为，最[1]\n[1] 注释文字。\n\n'
    second='聪明的人可以讲清楚。\n\n'
    def rows(text, specs):
        return [{'text':value,'start':text.index(value),'end':text.index(value)+len(value),
                 'x':40,'y':y,'size':size,'height':600,'bottom':0} for value,y,size in specs]
    pages=[rows(first,[('开头。',500,12),('继续说明。',480,12),('我认为，最[1]',460,12),('[1] 注释文字。',40,7)]),
           rows(second,[('聪明的人可以讲清楚。',500,12)])]
    d={'text':first+second,'headings':[],'page_offsets':[0,len(first)]}
    analyze(d,pages)
    assert {a['kind'] for a in d['annotations']}=={'note_reference','note_body'}
    d=document(d['text'],headings=d['headings'],annotations=d['annotations'],boundaries=d['boundaries'],source_format='pdf')
    chunks=chunks_for(d,{'start':0,'end':len(d['text'])},NarrationOptions(),split_text)
    assert any('最聪明的人' in c['text'] for c in chunks)
    assert '注释' not in ''.join(c['text'] for c in chunks)


def test_audiobook_highlights_skip_annotations_and_preserve_repeated_unicode():
    from audio_intel.audiobook import marked_text
    html = marked_text('😀甲[1] 甲', 10, ['😀甲', '甲'], [[0,24],[32,56]], 24,
                       {12,13,14}, [(12,15)])
    assert 'data-at="0.000000" data-end="1.000000">😀甲</span>' in html
    assert 'data-at="1.333333" data-end="2.333333">甲</span>' in html
    assert '<summary>原书注释</summary>[1]</details>' in html
    assert 'data-at' not in marked_text('甲',0,['错'],[[0,24]],24,set())


def test_book_citations_leave_informative_numbers_in_place():
    text = ('示例与正文。数组 nodes[1][2]。配方第②步用 85 克。\n'
            '引述〔1063〕。相关工作[1-2]，见说明。\n资料来源\n1. A. Source\n2. B. Source\n1063. C. Source')
    d = document(text)
    assert [text[a:b] for a,b in skipped_ranges(d,NarrationOptions())] == ['〔1063〕','[1-2]']


def test_printed_contents_keep_titles_and_recipe_amounts():
    from audio_intel.document_pdf import analyze
    contents = '目录\n第一章\n准备工作 2\n购买食材 5\n加工食材 8\n\n'
    body = '第一章\n4人份\n需要 85 克。'
    d = {'text':contents+body,'page_offsets':[0,len(contents)],
         'headings':[{'basis':'heading','offset':3,'title':'第一章'},
                     {'basis':'heading','offset':len(contents),'title':'第一章'}]}
    analyze(d,[[],[]])
    assert [d['text'][a['start']:a['end']] for a in d['annotations']] == ['2','5','8']
    assert [h['offset'] for h in d['headings']] == [len(contents)]


def test_visible_urls_keep_source_offsets_and_spelling():
    from audio_intel.document_urls import addresses, spoken_urls
    text = "视频 http\ns://example.com/watch?v=Az_5。以及 www.example.org. mail@book.com"
    links = list(addresses(text, pdf=True))
    assert [value for _, _, value in links] == ["https://example.com/watch?v=Az_5", "www.example.org"]
    assert text[links[0][0]:links[0][1]].startswith("http\ns:")
    assert "capital alfa zulu underscore five" in spoken_urls(links[0][2])


def test_audiobook_auxiliary_kinds_share_source_offsets_and_preserve_timing():
    from audio_intel.audiobook import OmittedRanges, marked_text
    from audio_intel.document_narration import KINDS

    words = {
        'page_number': '85', 'note_reference': '676', 'note_body': '注释跨越两个时间片。',
        'running_header_footer': 'Repeated header', 'toc_locator': '9 1',
        'url': 'https://exam\nple.org/reference', 'bibliography': 'Reference A.',
        'book_index': 'Index A.',
    }
    source = 'Body. ' + '\n'.join(words.values())
    annotations = [(source.index(words[k]), source.index(words[k])+len(words[k]), k) for k in KINDS]
    doc = document(source, annotations=[annotation(a,b,k,'test') for a,b,k in annotations])
    default = skipped_ranges(doc,NarrationOptions())
    assert [source[a:b] for a,b in default] == list(words.values())
    html = marked_text(source,0,[],[],1,OmittedRanges(default),annotations=annotations)
    for kind in words.keys()-{'note_body'}:
        assert 'book-'+kind in html
    assert '<sup class="book-note_reference">676</sup>' in html
    assert 'https://example.org/reference' in html
    assert html.count('<details class="note">') == 1
    spoken = marked_text('注释跨越两个时间片。',0,['注释跨','越两个时间片。'],[[0,1],[1,2]],1,
                        OmittedRanges([]),annotations=[(0,10,'note_body')])
    assert spoken.count('<aside class="note"') == 1 and spoken.count('data-at=') == 2


def test_pdf_contents_continuation_resolves_body_headings(tmp_path):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    from audio_intel.document_text import extract, segment

    writer = PdfWriter()
    for rows in (
        ['CONTENTS', 'Chapter 1: Arrival 0 3', 'Chapter 2: Departure 0 4', 'Chapter 3: Return 0 5'],
        ['Chapter 4: Morning 0 6', 'Chapter 5: Noon 0 7', 'Chapter 6: Night 0 8'],
        *([label, 'A paragraph follows.'] for label in
          ['Chapter 1: Arrival', 'Chapter 2: Departure', 'Chapter 3: Return',
           'Chapter 4: Morning', 'Chapter 5: Noon', 'Chapter 6: Night']),
    ):
        page = writer.add_blank_page(400, 600)
        font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
                                 NameObject('/BaseFont'): NameObject('/Helvetica')})
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
        stream = DecodedStreamObject()
        stream.set_data(' '.join(f'BT /F1 12 Tf 45 {550-18*i} Td ({value}) Tj ET'
                                 for i,value in enumerate(rows)).encode())
        page[NameObject('/Contents')] = writer._add_object(stream)
    source = tmp_path / 'contents.pdf'
    writer.write(source)
    parsed = extract(source, 5000, 10000)
    sections = segment(parsed)['sections']
    assert [(s['page_start'], s['title']) for s in sections[1:]] == [
        (3, 'Chapter 1: Arrival'), (4, 'Chapter 2: Departure'), (5, 'Chapter 3: Return'),
        (6, 'Chapter 4: Morning'), (7, 'Chapter 5: Noon'), (8, 'Chapter 6: Night'),
    ]
    assert sum(a['kind']=='toc_locator' for a in parsed['annotations']) == 6


def test_pdf_raised_reference_on_short_line_keeps_formula_and_adjacent_number(tmp_path):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    from audio_intel.document_text import extract

    writer = PdfWriter()
    body = [
        'BT /F1 12 Tf 45 550 Td (The first observation.) Tj 4 Ts /F1 7 Tf (1) Tj 0 Ts ET',
        'BT /F1 12 Tf 45 500 Td (Energy=mc) Tj 4 Ts /F1 7 Tf (2) Tj 0 Ts ET',
        'BT /F1 12 Tf 45 450 Td (A final argument wraps onto a short line) Tj ET',
        'BT /F1 12 Tf 45 435 Td (it.) Tj 4 Ts /F1 7 Tf (323) Tj 0 Ts ET',
        'BT /F1 12 Tf 45 385 Td (The ordinary value is 85.323.) Tj ET',
    ]
    sources = [f'BT /F1 12 Tf 45 {540-18*i} Td ({value}) Tj ET' for i,value in enumerate((
        'Sources', '1 First source.', '2 Second source.', '323 Later source.'))]
    ns = NameObject
    for commands in (body, sources):
        page = writer.add_blank_page(400, 600)
        font = DictionaryObject({ns('/Type'): ns('/Font'), ns('/Subtype'): ns('/Type1'), ns('/BaseFont'): ns('/Helvetica')})
        page[ns('/Resources')] = DictionaryObject({ns('/Font'): DictionaryObject({ns('/F1'): font})})
        stream = DecodedStreamObject()
        stream.set_data(' '.join(commands).encode())
        page[ns('/Contents')] = writer._add_object(stream)
    source = tmp_path / 'raised.pdf'
    writer.write(source)
    parsed = extract(source, 5000, 10000)
    text = parsed['text']
    ranges = skipped_ranges(parsed, NarrationOptions())
    assert [text[a:b] for a,b in ranges] == ['1', '323']
    spoken = spoken_slice(text, 0, parsed['page_offsets'][1], ranges, reflow=False)
    assert 'Energy=mc2' in spoken and 'it.323' not in spoken and '85.323' in spoken


def test_figure_text_keeps_historical_cue_and_only_hides_present_picture():
    from audio_intel.audiobook import OmittedRanges, marked_text

    text = 'Narrated title.\nPrinted into the picture.\nAn ordinary caption.'
    low = text.index('Printed')
    high = text.index('\n', low)
    chunks = ['Narrated title.', text[low:high], 'An ordinary caption.']
    times = [[0, 100], [110, 200], [210, 300]]
    text_html = marked_text(text, 0, chunks, times, 100, OmittedRanges([]))
    assert 'Printed into the picture.' in text_html
    picture_html = marked_text(text, 0, chunks, times, 100, OmittedRanges([]), images=[low],
                               image_text=[(low, high, 'image-0-0')])
    assert 'Printed into the picture.' not in picture_html and 'An ordinary caption.' in picture_html
    assert 'data-at="1.100000" data-end="2.000000" data-picture="image-0-0"' in picture_html
    combined = marked_text(text, 0, [text], [[0, 300]], 100, OmittedRanges([]), images=[low],
                           image_text=[(low, high, 'image-0-0')])
    assert 'class="book-image-cue"' not in combined and 'data-at="0.000000"' in combined


def test_epub_technical_text_stays_hidden_when_explicitly_narrated():
    from audio_intel.audiobook import OmittedRanges, marked_text

    chunks = ['说明', 'SHA-256: ' + 'a'*64, '后文']
    text = '\n'.join(chunks)
    offset = 100
    lo = offset + text.index('SHA')
    hi = lo + len(chunks[1])
    technical = [[0, 50], [lo, hi], [500, 510]]
    spans = marked_text(text, offset, chunks, [(0, 10), (10, 20), (20, 30)], 10,
                        OmittedRanges([]), technical_ranges=technical)
    assert 'SHA-256' not in spans and '说明' in spans and '后文' in spans
    assert 'class="book-technical-cue" tabindex="-1" data-at="1.000000" data-end="2.000000"' in spans
    combined = marked_text(text, offset, [text], [(0, 30)], 10, OmittedRanges([]), technical_ranges=technical)
    assert 'book-technical-cue' not in combined and 'SHA-256' not in combined
    assert combined.count('data-at="0.000000"') == 2


def test_pdf_page_counter_joins_glyph_fragments():
    from audio_intel.document_pdf import analyze

    pages = [f'Body preserves 85.\n{n}\n\n' for n in range(81, 85)]
    offsets = [sum(map(len, pages[:i])) for i in range(len(pages))]
    layouts = []
    for page, number in zip(pages, range(81, 85)):
        at = page.index('\n') + 1
        layouts.append([
            dict(text='Body preserves 85.', x=35, y=380, size=12, start=0, end=18, height=600, bottom=0),
            *(dict(text=digit, x=185+i*6, y=26, size=10, start=at+i, end=at+i+1,
                   height=600, bottom=0) for i, digit in enumerate(str(number))),
        ])
    parsed = dict(text=''.join(pages), page_offsets=offsets, headings=[])
    analyze(parsed, layouts)
    assert [parsed['text'][a['start']:a['end']] for a in parsed['annotations'] if a['kind']=='page_number'] == [
        '81', '82', '83', '84',
    ]


def test_pdf_running_footer_spacing_variants_preserve_offsets():
    from audio_intel.document_pdf import analyze

    footers = ['ANOTHER  CHAPTER ·  127', 'THE BOOK · 128', 'ANOTHER CHAPTER · 129',
               'THE BOOK · 130', 'ANOTHER  CHAPTER ·  131']
    body = 'Ordinary body and page 129 in a sentence.'
    pages = [f'{body}\n{footer}\n\n' for footer in footers]
    offsets = [sum(map(len, pages[:i])) for i in range(len(pages))]
    rows = [[dict(text=body, x=40, y=315, size=12, start=0, end=len(body), height=600, bottom=0),
             dict(text=footer, x=50, y=28, size=8, start=len(body)+1, end=len(body)+1+len(footer), height=600, bottom=0)]
            for footer in footers]
    parsed = dict(text=''.join(pages), page_offsets=offsets, headings=[])
    analyze(parsed, rows)
    assert [parsed['text'][a['start']:a['end']] for a in parsed['annotations']
            if a['kind']=='running_header_footer'] == footers[2::2]


def test_scan_crop_preserves_prose_and_skewed_multiline_caption():
    from audio_intel.document_pdf_images import _scan_captions, _scan_crop

    box = (80, 120, 480, 500)
    rows = [
        dict(text='This paragraph introduces the following diagram and stays in the narration.', start=0, x=82, y=488, size=10),
        dict(text='FIGURE 20. The beginning', start=100, x=300, y=230, size=9),
        dict(text='of the caption,', start=130, x=405, y=228, size=9),
        dict(text='with a continuation', start=150, x=300, y=216, size=9),
        dict(text='Garbled graphic label', start=180, x=200, y=210, size=9),
        dict(text='on the last line.', start=210, x=301, y=203, size=9),
    ]
    captions = _scan_captions(rows, box)
    assert captions == {100, 130, 150, 210}
    assert _scan_crop(box, [(rows[0], (82, 487, 460, 494))], captions) == (80, 120, 480, 486)


def test_epub_chapter_note_after_parenthesis_and_formula_superscript():
    from audio_intel.audiobook import OmittedRanges, marked_text
    from audio_intel.document_text import HtmlText, _epub_notes

    parser = HtmlText()
    parser.feed('<h1>20. Last Chapter</h1><p>Mass scales as mc<sup>2</sup>. '
                'It grew (by 14 per cent.)<sup>11</sup></p><h1>Notes</h1>'
                '<p class="endnote1">20. Last Chapter</p><p class="endnote">11 A source.</p>')
    text = ''.join(parser.parts)
    annotations = []
    _epub_notes(text, parser.headings, {}, {}, {}, parser.note_styles, parser.superscripts, annotations)
    refs = [a for a in annotations if a['kind']=='note_reference']
    assert [text[a['start']:a['end']] for a in refs] == ['11']
    display = [(a['start'],a['end'],a['kind']) for a in [*annotations, *parser.inline_styles]]
    html = marked_text(text,0,[],[],1,OmittedRanges([]),annotations=display)
    assert 'mc<sup>2</sup>' in html
    assert '<sup class="book-note_reference">11</sup>' in html


def test_pdf_numbered_essays_keep_wrapped_titles_after_missing_number():
    from audio_intel.document_pdf_structure import recover_layout_headings

    rows = [
        [str(number), 'A. Writer', 'A Long Title:', 'Its Second Line', 'The actual prose begins here.']
        for number in (1, 2, 3, 4, 6, 7)
    ]
    pages = ['\n'.join(lines)+'\n\n' for lines in rows]
    layouts = [[dict(start=page.index(line), y=y, height=1000, bottom=0)
                for line, y in zip(lines, (890, 835, 735, 690, 605))]
               for page, lines in zip(pages, rows)]
    parsed = dict(text=''.join(pages), page_offsets=[sum(map(len, pages[:i])) for i in range(len(pages))],
                  headings=[], warnings=[])
    recover_layout_headings(parsed, layouts, None)
    assert [h['title'] for h in parsed['headings']] == ['A Long Title: Its Second Line']*6
