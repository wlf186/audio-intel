"""Small, generated examples for the offline regression checker."""
from collections import Counter
import json

from pypdf import PdfWriter
from pypdf.annotations import Link
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from audio_intel.document_narration import annotation, finish_analysis
from audio_intel.document_text import extract
from scripts import compare_document_parses as compare
from scripts import document_parse_audit as audit


def layout_pdf(path):
    writer = PdfWriter()
    page = writer.add_blank_page(400, 600)
    writer.add_blank_page(400, 600)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
    stream = DecodedStreamObject()
    stream.set_data(b'BT /F1 12 Tf 45 530 Td (Example) Tj 315 0 Td (2) Tj ET\n'
                    b'40 245 320 110 re S\nBT /F1 10 Tf 45 60 Td (Body) Tj 32 0 Td ([7]) Tj ET')
    page[NameObject('/Contents')] = writer._add_object(stream)
    writer.add_annotation(0, Link(rect=(40, 525, 380, 545), target_page_index=1))
    writer.add_annotation(0, Link(rect=(75, 56, 95, 72), target_page_index=1))
    writer.write(path)


def test_independent_artwork_and_links_even_if_extractions_agree(tmp_path):
    source = tmp_path/'source.pdf'
    layout_pdf(source)
    evidence = audit.source_evidence(source)
    assert evidence['markers'][1] == Counter({'[7]': 1})
    assert evidence['locators'][1] == Counter({'2': 1})
    assert evidence['artwork'] == {1}
    parsed, images, size = compare.fresh(source, pdf_v9=True)
    assert parsed['version'] == 9
    assert bool(images) == bool(size)
    parsed['annotations'] = []
    risks = audit.summary(parsed, [], evidence)['risk_pages']
    assert risks['missing_artwork'] == [1]
    assert risks['unresolved_linked_markers'] == [1]
    assert risks['unresolved_linked_locators'] == [1]
    for label, kind in (('[7]', 'note_reference'), ('2', 'toc_locator')):
        at = parsed['text'].index(label)
        parsed['annotations'].append(annotation(at, at+len(label), kind, 'fixture'))
    result = audit.summary(parsed, [{'offset': 1}], evidence)
    assert not result['risk_pages'] and not result['errors']
    parsed['annotations'][-1]['kind'] = 'page_number'
    assert audit.summary(parsed, [], evidence)['risk_pages']['unresolved_linked_locators'] == [1]


def test_review_pages_and_image_removal_are_independent_from_character_inventory():
    text = '2008 年\n2012 年\n2023 年\n示例\n标题\n成⻓\n\n我 们 都 在 听 书\n'
    doc = dict(text=text, text_hash='sample', source_format='pdf', page_offsets=[0], warnings=[], headings=[])
    finish_analysis(doc)
    evidence = dict(pages=1, markers={}, locators={}, artwork=set())
    risks = audit.summary(doc, [], evidence)['risk_pages']
    assert risks['detached_labels'] == risks['radicals'] == risks['spaced_han'] == [1]
    changed = dict(doc, text=text.replace('示例\n标题', '标题\n示例'),
                   annotations=[annotation(0, 4, 'note_reference', 'fixture')])
    result = compare.changes(doc, changed, [{'offset': 0, 'name': 'sample.jpg'}], [])
    assert result['inventory_match'] and result['reordered_pages'] == [1]
    assert result['removed']['image'] == dict(count=1, pages=[1])
    assert result['added']['note_reference'] == dict(count=1, pages=[1])
    assert not compare.changes(doc, dict(doc, text=text[1:]), [], [])['inventory_match']


def test_mispaired_dates_can_pass_inventory_and_chunk_checks():
    text = '2001 年 乙地任教\n2004 年 甲地读书\n2016 年 丙地工作\n'
    doc = dict(text=text, text_hash='sample', source_format='pdf', page_offsets=[0], warnings=[], headings=[])
    finish_analysis(doc)
    evidence = dict(pages=1, markers={}, locators={}, artwork=set(),
                    rows={1: ['2001年甲地读书', '2004年乙地任教', '2016年丙地工作']})
    assert audit.summary(doc, [], evidence)['risk_pages'] == {'label_body_mismatch': [1]}


def test_corpus_union_streams_deduplicated_sources_without_retaining_content(tmp_path, capsys):
    root = tmp_path/'documents'/'a'
    root.mkdir(parents=True)
    source = root/'source.txt'
    source.write_text('example document body', encoding='utf-8')
    (root/'parsed.json').write_text(json.dumps(extract(source, 1000, 1000)), encoding='utf-8')
    for name, data in [('duplicate', source.read_bytes()), ('historical', b'another private source')]:
        folder = tmp_path/'jobs'/name/'input'
        folder.mkdir(parents=True)
        (folder/'document-source.txt').write_bytes(data)
    before = {p: p.stat().st_mtime_ns for p in tmp_path.rglob('*')}
    assert compare.main(['--corpus', str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert 'private source' not in out and 'document body' not in out
    reports = [json.loads(s) for s in out.splitlines()]
    assert [r['baseline'] for r in reports] == ['retained', 'fresh_replay']
    assert all(not r['errors'] and not r['temporary_bytes'] for r in reports)
    assert before == {p: p.stat().st_mtime_ns for p in tmp_path.rglob('*')}
    assert compare.main([str(root)]) == 0
    assert json.loads(capsys.readouterr().out)['id'] == 'a'


def test_invalid_speech_order_fails_gate(tmp_path, capsys, monkeypatch):
    source = tmp_path/'source.txt'
    source.write_text('Some example', encoding='utf-8')
    (tmp_path/'parsed.json').write_text(json.dumps(extract(source, 1000, 1000)), encoding='utf-8')
    monkeypatch.setattr(audit, 'chunks_for', lambda *args: [{'source_start': 0, 'text': 'example Some'}])
    assert compare.main([str(tmp_path)]) == 1
    assert json.loads(capsys.readouterr().out)['errors'] == ['speech_order_section_1']
