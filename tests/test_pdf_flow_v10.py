"""Independent positive and negative cases for PDF reading and omission rules."""
from hashlib import sha256
from io import BytesIO
import json
import re
from types import SimpleNamespace

from pypdf import PdfReader, PdfWriter
from pypdf.annotations import Link

from audio_intel.audiobook import Book, OmittedRanges, marked_text
from audio_intel.document_api import diagnostics_for
from audio_intel.document_narration import NarrationOptions, chunks_for, finish_analysis, preview
from audio_intel.document_pdf_flow import repair_glyphs, resolve_flow
from audio_intel.document_pdf_references import resolve_references
from audio_intel.tts_text import split_text
from test_documents import document_client


def _runs(text):
    return [dict(start=m.start(), end=m.end(), text=m[0], size=10, y=500-18*i, x=45)
            for i, m in enumerate(re.finditer(r'[^\n]+', text))]


def _sample(linked=True):
    body = ('读者可以保留普通数字 42 和数组 a[1]。' * 5 +
            '\n01 第一件事。〔1〕〔2〕\n02 第二件事。〔3〕\n03 这条来自年份记录。〔年表〕\n示例〔1〕与〔99〕\n')
    sources = '资料出处与说明\n年表\u2003资料整理。\n〔1〕 第一份材料\n〔2〕 第二份材料\n〔3〕 第三份材料\n'
    text = body+sources+'后记\n这里的正文应当保留。'
    doc = dict(text=text, text_hash=sha256(text.encode()).hexdigest(), source_format='pdf',
               version=10, page_offsets=[0, len(body), len(body+sources)], warnings=[], annotations=[],
               headings=[dict(title=title, level=1, offset=at, basis='toc')
                         for title, at in [('正文', 0), ('资料出处与说明', len(body)), ('后记', len(body+sources))]])
    writer = PdfWriter()
    for _ in range(3):
        writer.add_blank_page(400, 600)
    marks = []
    if linked:
        for i, match in enumerate(re.finditer('〔[^〕]+〕', body)):
            y = 500-i*25
            marks.append(dict(start=match.start(), end=match.end(), x=100, y=y))
            writer.add_annotation(0, Link(rect=(99, y-1, 130, y+9), target_page_index=1 if i < 4 else 2))
        # Ordinary numbered items with internal links are not citations.
        writer.add_annotation(0, Link(rect=(45, 465, 60, 480), target_page_index=1))
    stream = BytesIO()
    writer.write(stream)
    resolve_references(doc, [marks, [], []], PdfReader(stream))
    finish_analysis(doc)
    return doc


def _spoken(doc, section, **options):
    return ''.join(c['text'] for c in chunks_for(doc, section, NarrationOptions(**options), split_text))


def test_named_numeric_and_adjacent_references_preserve_unrelated_content():
    doc = _sample()
    body, sources, end = preview(doc, 'auto', 1000, 50)['sections']
    assert body['speakable'] and not sources['speakable'] and end['speakable']
    refs = [a for a in doc['annotations'] if a['kind'] == 'note_reference']
    assert [doc['text'][a['start']:a['end']] for a in refs] == ['〔1〕', '〔2〕', '〔3〕', '〔年表〕']
    assert diagnostics_for(doc)[0]['pages'] == [1]
    result = _spoken(doc, body)
    assert '01 第一件事。 02' in result and '42 和数组 a[1]' in result
    assert '示例〔1〕与〔99〕' in result and '〔年表〕' not in result
    assert '第一份材料' in _spoken(doc, sources, skip_kinds=['note_reference'])
    assert '〔年表〕' in _spoken(doc, body, skip_enabled=False)
    mark = refs[1]
    spoken = _spoken(doc, body, analysis_revision=doc['analysis_revision'],
                     overrides=[dict(start=mark['start'], end=mark['end'], action='speak')])
    assert '第一件事。〔2〕' in spoken and '〔3〕' not in spoken
    no_links = _sample(linked=False)
    assert '〔年表〕' in _spoken(no_links, body) and '〔3〕' not in _spoken(no_links, body)


def test_reference_targets_included_only_with_published_chapter(tmp_path):
    doc = _sample()
    body, sources, end = preview(doc, 'auto', 1000, 50)['sections']
    manifest = dict(doc, extraction_version=10, sections=[body, end], read_only_sections=[sources],
                    narration_options=NarrationOptions().model_dump())
    (tmp_path/'input').mkdir()
    (tmp_path/'input/document.txt').write_text(doc['text'], encoding='utf-8', newline='')
    (tmp_path/'input/document.json').write_text(json.dumps(manifest), encoding='utf-8')
    result = dict(artifacts=[], document=dict(sections=[dict(body, duration=42, sample_rate=24000)]))
    job = dict(id='sample', request=dict(document=dict(title='Test', text_hash=doc['text_hash'])), result=result)
    for include in [False, True]:
        book = Book(job, tmp_path, [], include_read_only=include)
        markup = b''.join(book.html(book.sections, metadata_only=True)).decode()
        assert ('第一份材料' in markup) is include
        assert ('href="#note-' in markup) is include
        assert '〔1〕' in markup
        for anchor in re.findall(r'href="#(note-\d+)"', markup):
            assert markup.count('id="'+anchor+'"') == 1


def test_page_furniture_keeps_audio_alignment_and_moves_after_complete_sentence():
    part = '这里需要跨页说明一个重要概\n12\n\n'
    text = part+'念，接着讲。〔2〕\n新标题\n'
    page = text.index('12')
    doc = dict(text=text, headings=[], page_offsets=[0, len(part)], warnings=[],
               boundaries=[dict(offset=text.index('新标题'), kind='paragraph')],
               annotations=[dict(start=page, end=page+2, kind='page_number')])
    resolve_flow(doc, [_runs(part), _runs(text[len(part):])])
    html = marked_text(text, 0, ['这里需要跨页说明一个重要概念，接着讲。〔2〕', '新标题'],
                       [(0, 20), (21, 30)], 10, OmittedRanges([(page, page+2)]),
                       annotations=[(page, page+2, 'page_number')], reflow=True,
                       display_moves=doc['display_moves'], pdf_joins=set(doc['pdf_joins']))
    assert len(set(re.findall('data-at="([^"]+)"', html))) == 2
    assert '重要概念' in re.sub('<[^>]+>', '', html)
    assert html.index('接着讲') < html.index('>12<') < html.index('新标题')
    retained = marked_text(text, 0, [], [], 1, OmittedRanges([]),
                           annotations=[(page, page+2, 'page_number')], reflow=True,
                           display_moves=doc['display_moves'], pdf_joins=set(doc['pdf_joins']))
    assert '概\n12\n念' in re.sub('<[^>]+>', '', retained)


def test_glyph_consensus_preserves_offsets_latin_units_and_ambiguous_rows():
    text = '这 里 有 一 个 ⻛ 险。 GPU 3 W\n⻬，继续。\nx² = 3\n⻓\n'
    other = '这里有一个风险。 GPU 3 W\n齐，继续。\nx² = 3\n长\n长\n'
    source = SimpleNamespace(close=lambda: None, get_text_bounded=lambda: other)
    page = SimpleNamespace(close=lambda: None, get_textpage=lambda: source)
    warnings = []
    fixed, rows = repair_glyphs([page], 0, text, _runs(text), warnings)
    assert fixed == '这里有一个风险。 GPU 3 W\n齐，继续。\nx² = 3\n⻓\n'
    assert all(fixed[r['start']:r['end']] == r['text'] for r in rows)
    assert warnings and 'Page 1' in warnings[0]


def test_flow_offsets_are_absolute_in_partial_api_response(document_client, monkeypatch):
    from audio_intel import document_api as api
    client, _ = document_client
    doc = dict(text='🙂\n测试\n断行\n', version=10, source_format='pdf', text_hash='a'*64, pdf_joins=[1, 4, 7])
    monkeypatch.setattr(api, 'load_document', lambda *args: ({}, doc))
    monkeypatch.setattr(api, 'preview_images', lambda *args: (None, []))
    response = client.get('/api/v1/tts/document-imports/fixture/text?start=2&limit=5')
    assert response.json()['pdf_joins'] == [4] and response.json()['text'] == '测试\n断行'
    schema = client.get('/openapi.json').json()
    assert 'pdf_joins' in schema['components']['schemas']['DocumentText']['properties']
    assert 'PDF 解析 v10' in schema['info']['description']


def test_complete_linked_pdf_and_reordered_endnotes(tmp_path):
    """Build a real PDF whose content stream draws the label column before its title."""
    from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, NameObject
    from audio_intel.document_text import extract

    writer = PdfWriter()
    first, last = [writer.add_blank_page(400, 600) for _ in range(2)]
    def dictionary(**fields):
        return DictionaryObject({NameObject('/'+k): NameObject('/'+v) if isinstance(v, str) else v
                                 for k, v in fields.items()})

    cid = dictionary(Type='Font', Subtype='CIDFontType0', BaseFont='STSong-Light')
    font = dictionary(Type='Font', Subtype='Type0', BaseFont='STSong-Light', Encoding='UniGB-UTF16-H',
                      DescendantFonts=ArrayObject([writer._add_object(cid)]))
    resources = dictionary(Font=dictionary(F1=writer._add_object(font)))
    for page, title in [(first, '正文'), (last, '引文出处')]:
        writer.add_outline_item(title=title, page_number=page)
        page[NameObject('/Resources')] = resources
        commands = []
        def line(x, y, size, text):
            commands.append(f'BT /F1 {size} Tf {x} {y} Td <{text.encode("utf-16-be").hex()}> Tj ET')

        if page is first:
            line(30, 550, 18, title)
            for n in range(1, 5):
                y = 510-40*n
                line(30, y, 10, f'第{n}段保留的正文包含普通编号与年份。')
                line(220, y+2, 7, f'〔{n}〕')
                writer.add_annotation(page, Link(rect=(219, y, 250, y+12), target_page_index=1))
        else:
            for n in range(1, 5):
                line(30, 510-40*n, 8, f'〔{n}〕')
            line(30, 550, 18, title)
            for n in range(1, 5):
                line(90, 510-40*n, 10, f'资料条目{n}')
        stream = DecodedStreamObject()
        stream.set_data(' '.join(commands).encode('ascii'))
        page[NameObject('/Contents')] = writer._add_object(stream)
    path = tmp_path/'source.pdf'
    writer.write(path)
    doc = extract(path, 10000, 10000)
    body, sources = preview(doc, 'auto', 1000, 50)['sections']
    assert doc['text'][sources['start']:].startswith('引文出处\n〔1〕 资料条目1')
    assert '〔' not in _spoken(doc, body) and not sources['speakable']
    refs = [a for a in doc['annotations'] if a['kind'] == 'note_reference']
    assert len(refs) == 4 and all(a['reason'] == 'linked_source_entry' for a in refs)
    assert '〔4〕' in _spoken(doc, sources, skip_enabled=False)
