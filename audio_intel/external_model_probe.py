"""Verify visual inputs using generated media, without reading job artifacts."""
import asyncio
import base64
import io
import re
import secrets
import av
from typing import Literal

from fastapi import Depends, HTTPException
from PIL import Image

from . import db, optimization_engine as engine, optimization_provider as provider, optimization_store as store

Modality = Literal['image', 'images', 'video']
COLORS = {'red': '#ef1010', 'green': '#10df10', 'blue': '#1010ef', 'yellow': '#efef10'}


def data_url(mime, data):
    return f'data:{mime};base64,' + base64.b64encode(data).decode('ascii')


def media_parts(modality, colors):
    frames = [Image.new('RGB', (128, 128), COLORS[c]) for c in colors]
    if modality == 'video':
        output = io.BytesIO()
        with av.open(output, 'w', format='mp4') as video:
            stream = video.add_stream('libx264', rate=1)
            stream.width, stream.height, stream.pix_fmt = 128, 128, 'yuv420p'
            for frame in frames:
                for _ in range(2):
                    for packet in stream.encode(av.VideoFrame.from_image(frame)):
                        video.mux(packet)
            for packet in stream.encode():
                video.mux(packet)
        return [{'type': 'video_url', 'video_url': {'url': data_url('video/mp4', output.getvalue())}}]
    parts = []
    for frame in frames:
        output = io.BytesIO()
        frame.save(output, 'PNG')
        parts.append({'type': 'image_url', 'image_url': {'url': data_url('image/png', output.getvalue())}})
    return parts


def identity(config):
    return store.digest([config.get(k) for k in ('base_url','model','verified_at','credential_ref','use_proxy','extra_body')])


async def check(config, modality):
    colors = secrets.SystemRandom().sample(list(COLORS), 1 if modality == 'image' else 2)
    content = await asyncio.to_thread(media_parts, modality, colors)
    content.append({'type': 'text', 'text': 'Name each distinct screen color in appearance order. '
                    'Use only English color names separated by spaces.'})
    body = provider.request_body(config, {'messages': [{'role': 'user', 'content': content}]})
    async with engine.client(config) as client:
        response = await provider.completion(client, body)
    found = re.findall(r'\b(?:red|blue|green|yellow)\b', response.lower())
    return 'verified' if found == colors else 'mismatch'


def register(app, api, gate):
    root = '/api/v1/settings/external-models/profiles/{profile_id}/modalities'
    auth = Depends(api.require_api_key)

    @app.get(root, tags=['External models'], operation_id='getModelModalityChecks',
             description=api.bilingual('读取当前连接的能力验证记录。','Read modality checks for this connection.'))
    def evidence(profile_id: str, _: None = auth):
        config = store.selected_profile(profile_id)
        with db.connect() as c:
            rows = c.execute('SELECT modality,state,checked_at FROM model_modality_checks WHERE identity=?',
                             (identity(config),)).fetchall()
        return {row['modality']: dict(row) for row in rows}

    @app.post(root + '/{modality}', tags=['External models'], operation_id='checkModelModality',
              description=api.bilingual('使用生成的测试素材验证图像或原生视频。','Verify image or native video input with synthetic media.'))
    async def probe(profile_id: str, modality: Modality, _: None = auth):
        import httpx
        config = store.selected_profile(profile_id)
        if not config.get('verified_at'):
            raise HTTPException(409, 'Verify this model connection first')
        async with gate:
            try:
                state = await asyncio.wait_for(check(config, modality), 150)
            except httpx.HTTPStatusError as exc:
                state = 'rejected' if exc.response.status_code in (400, 415, 422) else 'error'
            except (OSError, TimeoutError, httpx.HTTPError, ValueError, provider.ContextWindowError):
                state = 'error'
        now = db.utcnow()
        with db.connect() as c:
            c.execute('INSERT OR REPLACE INTO model_modality_checks VALUES(?,?,?,?)',
                      (identity(config), modality, state, now))
        return {'modality': modality, 'state': state, 'checked_at': now}
