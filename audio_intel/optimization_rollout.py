"""Optional local observation of the first twenty accepted universal optimization runs."""
from __future__ import annotations

from contextlib import closing, contextmanager
import hashlib
import logging
from pathlib import Path
import re
import sqlite3

from . import db


LIMIT = 20
FILENAME = 'optimization-rollout.sqlite3'
LOG = logging.getLogger(__name__)


def ledger(chapters: bool = False) -> Path:
    return db.settings.log_dir / ('optimization-chapters-rollout.sqlite3' if chapters else FILENAME)


def _scope() -> str:
    # Isolated tests and benchmarks can share the log directory but use a
    # different job database. Never count them in a production cohort.
    return hashlib.sha256(str(db.settings.database_path.resolve()).encode()).hexdigest()


def start(revision: str, *, chapters=False) -> None:
    if not re.fullmatch(r'[a-f0-9]{40}', revision):
        raise ValueError('Use the full 40-character local deployment commit SHA')
    path = ledger(chapters)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection, connection:
        path.chmod(0o600)
        connection.execute('BEGIN IMMEDIATE')
        connection.execute('''CREATE TABLE IF NOT EXISTS deployment (
            id INTEGER PRIMARY KEY CHECK(id=1), revision TEXT, started TEXT, scope TEXT)''')
        connection.execute('''CREATE TABLE IF NOT EXISTS runs (
            run_id TEXT PRIMARY KEY, job_id TEXT NOT NULL, mode TEXT, accepted TEXT,
            first_outcome TEXT, last_outcome TEXT, unexpected_pauses INTEGER DEFAULT 0,
            requested_pauses INTEGER DEFAULT 0, failures INTEGER DEFAULT 0, resumes INTEGER DEFAULT 0,
            published INTEGER DEFAULT 0, first_export INTEGER, export_error INTEGER,
            exported INTEGER DEFAULT 0, export_recovered INTEGER DEFAULT 0)''')
        connection.execute('INSERT OR IGNORE INTO deployment VALUES(1,?,?,?)', (revision, db.utcnow(), _scope()))
        if connection.execute('SELECT revision,scope FROM deployment').fetchone() != (revision, _scope()):
            raise ValueError('A different deployment is recorded. Archive its ledger before starting another.')


def _observe(operation, chapters=False) -> None:
    try:
        path = ledger(chapters)
        if not path.is_file():
            return
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=rw', uri=True, timeout=1)) as conn, conn:
            scope = conn.execute('SELECT scope FROM deployment').fetchone()
            if scope and scope[0] == _scope():
                operation(conn)
    except (OSError, sqlite3.Error):
        # Optional diagnostics cannot interrupt a real task or mask an export error.
        LOG.warning('Optimization rollout observation unavailable', exc_info=True)


def _add(conn, run_id, job_id, mode, accepted):
    conn.execute('''INSERT OR IGNORE INTO runs(run_id,job_id,mode,accepted)
                    SELECT ?,?,?,? WHERE ? >= (SELECT started FROM deployment)
                    AND (SELECT count(*) FROM runs) < ?''', (run_id, job_id, mode, accepted, accepted, LIMIT))


def admitted(run_id: str, job_id: str, config: dict, accepted: str) -> None:
    chapters = config.get('reading_plan_version') == 3
    if chapters or config.get('joint_workflow_version') == 2:
        _observe(lambda conn: _add(conn, run_id, job_id, config['rewrite_mode'], accepted), chapters)


_COUNTER = {'paused': 'unexpected_pauses', 'user_paused': 'requested_pauses',
            'failed': 'failures', 'published': 'published'}


def _outcome(conn, run_id, state):
    # Idempotent on reconciliation. A resume changes last_outcome to queued.
    column = _COUNTER.get(state)
    increment = f',{column}={column}+1' if column else ''
    conn.execute(f'''UPDATE runs SET first_outcome=coalesce(first_outcome,?), last_outcome=?{increment}
                     WHERE run_id=? AND last_outcome IS NOT ?''', (state, state, run_id, state))


def observe_existing(operation):
    for chapters in (False, True):
        _observe(operation, chapters)


def outcome(run_id: str, state: str) -> None:
    observe_existing(lambda conn: _outcome(conn, run_id, state))


def resumed(run_id: str) -> None:
    observe_existing(lambda conn: conn.execute(
        "UPDATE runs SET resumes=resumes+1,last_outcome='queued' WHERE run_id=? AND last_outcome IS NOT 'queued'",
        (run_id,)))


@contextmanager
def observe_export(job_id: str, run_id: str | None):
    if not run_id:
        yield
        return
    try:
        yield
    except Exception as exc:
        status = getattr(exc, 'status_code', 500)
        observe_existing(lambda conn: conn.execute('''UPDATE runs SET first_export=coalesce(first_export,?),
                     export_error=? WHERE run_id=? AND job_id=? AND export_error IS NOT ?''', (status, status, run_id, job_id, status)))
        raise
    else:
        observe_existing(lambda conn: conn.execute('''UPDATE runs SET first_export=coalesce(first_export,200),
                     exported=1,export_recovered=(export_error IS NOT NULL)
                     WHERE run_id=? AND job_id=? AND (exported=0 OR (export_error IS NOT NULL AND export_recovered=0))''', (run_id, job_id)))


def reconcile(source: sqlite3.Connection) -> None:
    """At service startup recover submissions and outcomes committed before a process exit."""
    def scan(conn):
        started = conn.execute('SELECT started FROM deployment').fetchone()[0]
        for row in source.execute('''SELECT id,job_id,json_extract(config_json,'$.rewrite_mode'),created_at,state
                    FROM transcript_optimizations WHERE created_at>=? AND json_extract(config_json,?)=?
                    ORDER BY created_at,id LIMIT ?''', (started, '$.reading_plan_version' if chapters else '$.joint_workflow_version', 3 if chapters else 2, LIMIT)):
            run_id, job_id, mode, accepted, state = row
            _add(conn, run_id, job_id, mode, accepted)
            previous = conn.execute('SELECT last_outcome FROM runs WHERE run_id=?', (run_id,)).fetchone()
            if state == 'paused' and previous and previous[0] == 'user_paused':
                continue
            if state in ('succeeded', 'failed', 'paused', 'deleting'):
                _outcome(conn, run_id, {'succeeded': 'published', 'deleting': 'user_deleted'}.get(state, state))
    for chapters in (False, True):
        _observe(scan, chapters)


def report(*, chapters=False) -> dict:
    path = ledger(chapters)
    if not path.exists():
        return {'active': False, 'observed': 0, 'target': LIMIT}
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        deployment = conn.execute('SELECT * FROM deployment').fetchone()
        if deployment['scope'] != _scope():
            return {'active': False, 'observed': 0, 'target': LIMIT, 'reason': 'different_database'}
        rows = [dict(row) for row in conn.execute('SELECT * FROM runs ORDER BY accepted,run_id')]
    return {'active': True, 'revision': deployment['revision'], 'started_at': deployment['started'],
            'observed': len(rows), 'target': LIMIT, 'awaiting_submission': LIMIT - len(rows),
            'awaiting_first_outcome': sum(r['first_outcome'] is None for r in rows),
            'first_submission_published': sum(r['first_outcome'] == 'published' for r in rows),
            'first_submission_unexpected_pause_or_failure': sum(r['first_outcome'] in ('paused', 'failed') for r in rows),
            'first_submission_user_paused': sum(r['first_outcome'] == 'user_paused' for r in rows),
            'unexpected_pause_or_failure_runs': sum(bool(r['unexpected_pauses'] or r['failures']) for r in rows),
            'user_paused_runs': sum(bool(r['requested_pauses']) for r in rows),
            'manually_resumed_runs': sum(bool(r['resumes']) for r in rows),
            'successfully_exported_runs': sum(bool(r['exported']) for r in rows),
            'first_export_errors': sum(r['first_export'] is not None and r['first_export'] >= 400 for r in rows),
            'export_error_runs': sum(r['export_error'] is not None for r in rows),
            'export_recovered_runs': sum(bool(r['export_recovered']) for r in rows), 'runs': rows}
