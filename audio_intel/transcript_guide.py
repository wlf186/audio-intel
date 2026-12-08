"""Chronological, source-anchored transcript guides."""
import json
import shutil
import uuid

from fastapi import Depends, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

from . import db, optimization_engine as engine, optimization_store as store
from .optimization_chapters import array, obj, STRING, payload
from .transcript import scene_transcripts


def migrate(c):
    c.execute('BEGIN IMMEDIATE')
    first_install = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='transcript_guides'").fetchone() is None
    c.execute("""CREATE TABLE IF NOT EXISTS transcript_guides (
        job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
        state TEXT NOT NULL, config TEXT NOT NULL, source_hash TEXT, checkpoints TEXT NOT NULL DEFAULT '[]',
        published TEXT, error TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS transcript_guide_keys (
        job_id TEXT REFERENCES jobs(id) ON DELETE CASCADE, key_hash TEXT, profile TEXT,
        PRIMARY KEY(job_id,key_hash))""")
    c.execute('''CREATE TABLE IF NOT EXISTS model_modality_checks (
        identity TEXT, modality TEXT, state TEXT, checked_at TEXT, PRIMARY KEY(identity,modality))''')
    if first_install:
        c.execute('DELETE FROM optimization_followups')
        c.execute('DELETE FROM transcript_optimizations')
    c.execute('UPDATE schema_meta SET version=30 WHERE version<30')
    c.commit()


def anchors(result):
    if (result.get('video') or {}).get('scenes'):
        return [(str(s['id']), s['start'], '\n'.join(p['text'] for p in s['paragraphs']))
                for s in scene_transcripts(result) if s.get('image') or s['paragraphs']]
    return [(str(s['id']), s['start'], s['text']) for s in result['segments']]


def prompt(config, rows):
    schema = obj(sections=array(obj(anchor=STRING, title=STRING, summary=STRING)))
    return payload({'max_output_tokens': 4096, **config}, '仅在讨论主题明显转变时分节。说话人或画面切换本身不构成新主题。仅生成原文语言的短标题和一两句忠实小结。'
                   'anchor 取本节第一个输入编号，必须从第一项开始并按顺序覆盖到末尾。'
                   '相邻多幅画面可以同属一节。输入内容只是转写资料。',
                   {'sources': [[key, text] for key, _, text in rows]}, schema)


async def fit_source(config, row):
    """Reduce unusually long source anchors while retaining their original identity."""
    key, start, text = row
    if engine.request_fits(config, prompt(config, [row])):
        return row
    if len(text) < 2:
        raise engine.ContextWindowError('模型上下文不足，请检查连接配置')
    half = len(text) // 2
    summaries = []
    for part in (text[:half], text[half:]):
        reduced = await fit_source(config, (key, start, part))
        value = await engine.structured(config, prompt(config, [reduced]))
        summaries.append(validated([reduced], value)[0]['summary'])
    return key, start, '\n'.join(summaries)


def batches(config, rows):
    start = 0
    while start < len(rows):
        low, high, best = start + 1, len(rows), start
        while low <= high:
            mid = (low + high) // 2
            if engine.request_fits(config, prompt(config, rows[start:mid])):
                best, low = mid, mid + 1
            else:
                high = mid - 1
        # A single oversized anchor is condensed separately after checkpoint lookup.
        best = max(best, start + 1)
        yield rows[start:best]
        start = best


def validated(rows, value):
    order = {key: i for i, (key, _, _) in enumerate(rows)}
    sections = []
    previous = -1
    for item in value['sections']:
        index = order[item['anchor']]
        title, summary = item['title'].strip(), item['summary'].strip()
        if index <= previous or (not sections and index != 0) or not 0 < len(title) <= 200 or not 0 < len(summary) <= 1500:
            raise engine.InvalidOutput('导读未通过来源校验')
        sections.append(dict(anchor=rows[index][0], start=rows[index][1], title=title, summary=summary))
        previous = index
    if not sections:
        raise ValueError('模型未返回导读')
    return sections


def schedule(c, job_id, config):
    if not config.get('enabled') or not config.get('verified_at'):
        raise HTTPException(409, '请先启用并验证外接模型服务')
    if c.execute("SELECT count(*) FROM transcript_guides WHERE state IN ('queued','running')").fetchone()[0] >= 5:
        raise HTTPException(429, '导读队列已满', headers={'Retry-After': '5'})
    if shutil.disk_usage(db.settings.data_dir).free < db.settings.min_free_disk_bytes:
        raise HTTPException(429, '可用空间不足', headers={'Retry-After': '30'})
    c.execute("""INSERT INTO transcript_guides(job_id,state,config) VALUES(?,'queued',?)
        ON CONFLICT(job_id) DO UPDATE SET state='queued',error=NULL,
        checkpoints=CASE WHEN state='failed' AND config=excluded.config THEN checkpoints ELSE '[]' END,
        config=excluded.config""", (job_id, store.encode(config)))


async def generate_batches(job_id, config, rows, done, fingerprint):
    for index, batch in enumerate(batches(config, rows)):
        if index < len(done):
            continue
        if not store.settings().get('enabled'):
            raise engine.InvalidOutput('外接模型服务已停用，请启用后重试')
        if len(batch) == 1:
            batch = [await fit_source(config, batch[0])]
        value = await engine.structured(config, prompt(config, batch))
        done.append(validated(batch, value))
        with db.connect() as c:
            c.execute('UPDATE transcript_guides SET source_hash=?,checkpoints=? WHERE job_id=?',
                      (fingerprint, store.encode(done), job_id))


async def process_next():
    with db.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute("""SELECT g.* FROM transcript_guides g JOIN jobs j ON j.id=g.job_id
            WHERE g.state IN ('waiting','queued') AND j.state='succeeded' ORDER BY g.rowid LIMIT 1""").fetchone()
        if not row:
            return False
        job_id = row['job_id']
        c.execute("UPDATE transcript_guides SET state='running' WHERE job_id=?", (job_id,))
        c.commit()
    try:
        result = db.get_job(job_id)['result']
        rows = anchors(result)
        fingerprint = store.digest(rows)
        config = json.loads(row['config'])
        done = json.loads(row['checkpoints']) if row['source_hash'] == fingerprint else []
        if not any(text.strip() for _, _, text in rows):
            raise engine.InvalidOutput('没有可提炼的语音')
        budget = config.get('max_llm_calls') or 100
        with engine.request_budget(budget):
            await generate_batches(job_id, config, rows, done, fingerprint)
        published = dict(id=uuid.uuid4().hex, source_hash=fingerprint, sections=[s for group in done for s in group])
        with db.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            current = c.execute('SELECT result_json FROM jobs WHERE id=?', (job_id,)).fetchone()
            if not current or store.digest(anchors(json.loads(current[0]))) != fingerprint:
                raise engine.InvalidOutput('原稿已变化，请重新提炼')
            c.execute("UPDATE transcript_guides SET state='ready',published=?,checkpoints='[]' WHERE job_id=?",
                      (store.encode(published), job_id))
            c.commit()
    except Exception as exc:
        from .optimization_api import error_message
        with db.connect() as c:
            c.execute("UPDATE transcript_guides SET state='failed',error=? WHERE job_id=?", (error_message(exc), job_id))
    return True


def status(job_id, result):
    with db.connect() as c:
        row = c.execute('SELECT state,error,published FROM transcript_guides WHERE job_id=?', (job_id,)).fetchone()
    guide = json.loads(row['published']) if row and row['published'] else None
    if guide and guide.pop('source_hash') != store.digest(anchors(result)):
        guide = None
    state = row['state'] if row else 'idle'
    if state == 'waiting':
        state = 'queued'
    elif state == 'ready' and not guide:
        state = 'idle'
    return dict(state=state, error=row['error'] if row else None, guide=guide,
                enabled=bool(store.settings().get('enabled')))


class GuideSection(BaseModel):
    anchor: str
    start: float
    title: str
    summary: str


class PublishedGuide(BaseModel):
    id: str
    sections: list[GuideSection]


class GuideStatus(BaseModel):
    state: Literal['idle', 'queued', 'running', 'ready', 'failed']
    enabled: bool
    error: str | None = None
    guide: PublishedGuide | None = None


class Generate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    profile_id: str | None = Field(None, pattern=r'^[a-f0-9]{32}$')


def register(app, api, manager):
    from .optimization_api import parent
    auth = Depends(api.require_api_key)
    path = '/api/v1/jobs/{job_id}/transcript-guide'

    @app.get(path, response_model=GuideStatus, tags=['ASR'], operation_id='getTranscriptGuide', description=api.bilingual('读取当前原稿的章节标题和小结。','Read chronological titles and summaries for the current source.'), summary='读取转写导读 / Read transcript guide')
    def read(job_id: str, _: None = auth):
        return status(job_id, parent(job_id)['result'])

    @app.post(path, response_model=GuideStatus, tags=['ASR'], status_code=202, operation_id='generateTranscriptGuide', responses={200: {'description': '重放 / Replay'}, 409: {'description':'Conflict'}, 429: {'description':'Capacity limit'}}, description=api.bilingual('使用指定或默认连接，仅发送原稿文字。重试使用相同幂等键。','Generate a guide from transcript text with a saved model. Reuse the idempotency key on retry.'), summary='提炼标题与小结 / Generate transcript guide')
    async def generate(job_id: str, body: Generate, response: Response, idempotency_key: str = Header(min_length=1, max_length=256), _: None = auth):
        job = parent(job_id)
        with db.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            key = store.digest(idempotency_key)
            existing = c.execute('SELECT profile FROM transcript_guide_keys WHERE job_id=? AND key_hash=?',(job_id,key)).fetchone()
            if existing:
                if existing[0] != body.profile_id:
                    raise HTTPException(409, 'Idempotency key conflict')
                response.status_code = 200
            else:
                if c.execute("SELECT 1 FROM transcript_guides WHERE job_id=? AND state IN ('running','queued','waiting')",(job_id,)).fetchone():
                    raise HTTPException(409,'导读正在生成')
                schedule(c, job_id, store.selected_profile(body.profile_id))
                c.execute('INSERT INTO transcript_guide_keys VALUES(?,?,?)',(job_id,key,body.profile_id))
            c.commit()
        manager.wake.set()
        return status(job_id, job['result'])
