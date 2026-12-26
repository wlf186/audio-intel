"""Whole-book export selections must not change a task or its original artifacts."""
from dataclasses import replace
from pathlib import Path
import re

import pytest

from audio_intel.document_download import in_use, lease, mp3_stream, compact_mp3
from audio_intel.document_metadata import tags
from test_documents import document_client
from test_document_metadata import synthesize


@pytest.fixture
def book(document_client):
    client, config = document_client
    job = synthesize(client, config, text='# Front\n\nForeword.\n\n# Body\n\nLonger body.\n\n# End\n\nThe end.')
    sections = job['result']['document']['sections']
    return client, config, job, f"/api/v1/jobs/{job['id']}/document", [s['id'] for s in sections]


def test_export_selected_in_book_order(book):
    client, _, job, base, ids = book
    endpoint = base+'/download'
    whole = client.get(endpoint, params={'mode': 'html_complete'})
    assert f'data-book="{job["id"]}"' in whole.text
    assert 'id="book-cover"' not in whole.text and '<link rel="icon"' not in whole.text
    reverse = client.post(endpoint, params={'mode': 'html_complete'}, data={'section_ids': ids[::-1]})
    assert reverse.content == whole.content
    selected = {'section_ids': [ids[2], ids[0]]}
    size = client.post(base+'/estimate', data=selected).json()
    assert not size['has_cover'] and size['read_only_count'] == 0
    assert 'chapters_bytes' not in size
    names = [job['result']['document']['sections'][i]['artifact_name'] for i in (0, 2)]
    paths = {a['name']: Path(a['path']) for a in job['result']['artifacts']}
    files = [(name, paths[name]) for name in names]
    assert size['mp3_original_bytes'] == sum(p.stat().st_size for _, p in files)
    meta = tags(job['request'], job['request']['document']['title'] + ' · 完整音频')
    for quality, encoder in [('original', mp3_stream), ('compact', compact_mp3)]:
        response = client.post(endpoint, params={'mode': 'complete', 'quality': quality}, data=selected)
        assert response.status_code == 200 and response.content == b''.join(encoder(files, meta))
        html = client.post(endpoint, params={'mode': 'html_complete', 'quality': quality}, data=selected)
        assert html.status_code == 200 and '-selected' in html.headers['content-disposition']
        assert 'Longer body.' not in html.text and ids[1] not in html.text
        assert html.text.index('Foreword.') < html.text.index('The end.')
        assert re.findall('data-id="([^"]+)"', html.text) == ids[::2]
        assert f'data-book="{job["id"]}:selection:' in html.text
        assert html.text.count('type="application/octet-stream"') == 2
        if quality == 'original':
            assert abs(size['original_bytes'] - len(html.content)) < 512
    assert not in_use(job['id'])
    assert client.get(endpoint, params={'mode': 'html_complete'}).content == whole.content
    assert client.get(base+'/estimate').json()['original_bytes'] > size['original_bytes']
    # Unselected media are neither opened nor validated on a subset download.
    paths[job['result']['document']['sections'][1]['artifact_name']].unlink()
    assert client.get(endpoint, params={'mode': 'complete'}).status_code == 404
    assert client.post(endpoint, params={'mode': 'complete'}, data=selected).status_code == 200


def test_export_form_scope_and_auth(book, monkeypatch):
    from audio_intel import api
    from contextlib import ExitStack
    client, config, job, base, ids = book
    endpoint = base+'/download?mode=complete'
    for path in (base+'/estimate', endpoint):
        assert client.get(path+('&' if '?' in path else '?')+'section_ids='+ids[0]).status_code == 422
        for bad in ([], [''], ['invalid'], [ids[0], ids[0]], [ids[1], 'unknown']):
            assert client.post(path, data={'section_ids': bad}).status_code == 422
        assert client.post(path, data={'section_ids': ids, 'foo': 'bar'}).status_code == 422
        assert client.post(path, data={'section_ids': 'x'*1024**2}).status_code == 413
        assert client.post(path, files={'section_ids': (None, ids[0])}).status_code == 422
        assert client.post(path, data={'section_ids': ids, 'include_read_only': ['true', 'false']}).status_code == 422
    for mode in ('reader', 'html_section', 'html_sections', 'sections'):
        assert client.post(base+'/download', params={'mode': mode}, data={'section_ids': ids}).status_code == 422
    assert client.post(endpoint, data={'section_ids': ids, 'include_read_only': 'false'}).status_code == 422
    assert client.post(endpoint+'&section_id=bad', data={'section_ids': ids}).status_code == 422
    with ExitStack() as stack:
        for _ in range(config.max_document_downloads):
            stack.enter_context(lease(job['id'], config.max_document_downloads))
        response = client.post(endpoint, data={'section_ids': ids})
        assert response.status_code == 429 and response.headers['Retry-After'] == '5'
    assert not in_use(job['id'])
    monkeypatch.setattr(api, 'settings', replace(config, api_key='export-test-only'))
    assert client.post(endpoint, data={'section_ids': 'x'*1024**2}).status_code == 401
    auth = {'Authorization': 'Bearer export-test-only'}
    assert client.post('/api/v1/auth/session', headers=auth).status_code == 204
    for path in (base+'/estimate', endpoint):
        for headers, status in [({'Origin':'https://elsewhere.test'}, 403), ({'Origin':'http://testserver'}, 200), (auth, 200)]:
            assert client.post(path, data={'section_ids': ids}, headers=headers).status_code == status


def test_long_export_selection_form(book, monkeypatch):
    from audio_intel import api
    from audio_intel.audiobook import Book
    client, _, job, base, ids = book
    first = job['result']['document']['sections'][0]
    sections = [dict(first, id=f'{i:024x}') for i in range(2000)]
    job['result']['document']['sections'] = sections
    monkeypatch.setattr(api, 'job_or_404', lambda _: job)
    def estimate(self, **kwargs):
        assert [s['id'] for s in self.sections] == [s['id'] for s in sections]
        return dict(original_bytes=5, compact_bytes=4, mp3_original_bytes=3, mp3_compact_bytes=2,
                    has_cover=False, read_only_count=0)
    monkeypatch.setattr(Book, 'estimate', estimate)
    assert client.post(base+'/estimate', data={'section_ids': [s['id'] for s in reversed(sections)]}).status_code == 200


def test_cli_download_of_retained_job_without_new_synthesis(book, monkeypatch, tmp_path):
    import sys
    from contextlib import nullcontext
    from scripts import tts_document
    client, _, job, base, ids = book
    monkeypatch.setattr(tts_document.httpx, 'Client', lambda **kwargs: nullcontext(client))
    target = tmp_path / 'selected.html'
    monkeypatch.setattr(sys, 'argv', ['tts_document.py', '--job-id', job['id'], '--download-mode', 'html_complete',
                                     '--download-section-id', ids[2], '--download-section-id', ids[0],
                                     '--omit-read-only', '--output', str(target)])
    tts_document.main()
    content = target.read_text(encoding='utf-8')
    assert re.findall('data-id="([^"]+)"', content) == ids[::2]
