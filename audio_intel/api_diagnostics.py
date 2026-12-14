"""Bounded, local diagnostics for a single supervised API."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import time

from . import __version__
from .config import settings

LIMIT = 20 * 1024**2


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def logger_for(name: str) -> logging.Logger:
    logger = logging.getLogger('audio_intel.' + name)
    logger.propagate = False
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = RotatingFileHandler(settings.log_dir / (name + '.log'), maxBytes=LIMIT,
                                      backupCount=5, encoding='utf-8', delay=True)
        handler.handleError = lambda record: None
        logger.addHandler(handler)
    return logger


def record(logger: logging.Logger, **fields) -> None:
    try:
        logger.info(json.dumps(dict(time=timestamp(), pid=os.getpid(), **fields), ensure_ascii=False))
    except Exception:
        pass


def recent_requests(path: Path, pid: int) -> list[dict]:
    rows = []
    try:
        with path.open('rb') as stream:
            stream.seek(max(0, path.stat().st_size - 65536))
            for line in stream:
                try:
                    row = json.loads(line)
                    if isinstance(row, dict) and row.get('pid') == pid and row.get('event') == 'request':
                        rows.append({k: row.get(k) for k in ('time', 'method', 'route', 'status', 'ms', 'active')})
                except (UnicodeError, ValueError):
                    continue
    except OSError:
        pass
    return rows[-40:]


class RequestLog:
    def __init__(self, app):
        self.app = app
        self.active = 0
        self.logger = logger_for('api')
        record(self.logger, event='startup', supervisor=os.getppid(), version=__version__,
               profile=settings.deployment_profile)

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['path'] == '/api/v1/health':
            return await self.app(scope, receive, send)
        started = time.monotonic()
        status = None
        self.active += 1

        async def forward(message):
            nonlocal status
            if message['type'] == 'http.response.start':
                status = message['status']
            await send(message)

        try:
            await self.app(scope, receive, forward)
        finally:
            self.active -= 1
            method = scope['method']
            record(self.logger, event='request', active=self.active, status=status,
                   method=method if method in ('GET', 'POST', 'PUT', 'DELETE', 'HEAD', 'PATCH', 'OPTIONS') else 'OTHER',
                   route=getattr(scope.get('route'), 'path', '<unmatched>')[:180],
                   ms=round((time.monotonic() - started) * 1000))
