"""Durable accounting for transcript guide calls."""
import time

from . import db


class BudgetLimit(Exception):
    pass


def begin(job_id, repair=False):
    with db.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        updated = c.execute("""UPDATE transcript_guides SET used=used+1,repairs=repairs+?
            WHERE job_id=? AND state='running' AND used<call_limit""", (int(repair),job_id))
        if not updated.rowcount:
            raise BudgetLimit()
        identifier = c.execute('INSERT INTO guide_calls(job_id,started) VALUES(?,?)',
                         (job_id,time.time())).lastrowid
        c.commit()
        return identifier


def finish(call_id, failed, usage):
    with db.connect() as c:
        c.execute("""UPDATE guide_calls SET finished=?,failed=?,input_tokens=?,output_tokens=?
            WHERE id=?""", (time.time(),int(failed),usage.get('prompt_tokens'),
                             usage.get('completion_tokens'),call_id))


def activity(job_id):
    with db.connect() as c:
        c.execute('BEGIN')
        row = c.execute("""SELECT elapsed,run_id,state,used,call_limit,estimate,phase,done,total,repairs
            FROM transcript_guides WHERE job_id=?""", (job_id,)).fetchone()
        if not row:
            return None
        totals = c.execute("""SELECT sum(input_tokens) AS input_tokens,sum(output_tokens) AS output_tokens,
            count(input_tokens) AS input_recorded,count(output_tokens) AS output_recorded,
            count(*) FILTER(WHERE failed=1) AS failed_calls,
            sum(max(0,finished-started)) AS call_seconds FROM guide_calls WHERE job_id=?""",(job_id,)).fetchone()
        return {**dict(row), **dict(totals)}
