"""Sample edits publish a new audio file and its matching metadata together."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import db, reference_ranges
from .document_download import deletion_guard
from .library_store import audio_path, digest
from .waveforms import cache_path


class TrimRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    mode: Literal["copy", "replace"]
    audio_revision: str = Field(min_length=1, max_length=64)
    start_seconds: float = Field(ge=0, strict=True)
    end_seconds: float = Field(gt=0, strict=True)
    name: str | None = None
    transcript: str | None = None
    language: str | None = None


def clip_text(sample: dict, start: float, end: float, duration: float, supplied: str | None) -> tuple[str, list]:
    text = sample.get("transcript") or ""
    try:
        mapped = reference_ranges.aligned_words(text, sample.get("words") or [], duration)
    except ValueError:
        mapped = []
    inside = [w for w in mapped if start <= w["start"] and w["end"] <= end]
    crossed = any(w["start"] < edge < w["end"] for w in mapped for edge in (start, end))
    if inside and not crossed:
        first, last = inside[0], inside[-1]
        begin = 0 if first is mapped[0] else first["text_start"]
        stop = len(text) if last is mapped[-1] else last["text_end"]
        exact = text[begin:stop].strip()
        if supplied is None or supplied.strip() == exact:
            return exact, [dict(text=text[w["text_start"]:w["text_end"]],
                                start=round(w["start"] - start, 9),
                                end=min(end - start, round(w["end"] - start, 9))) for w in inside]
    if not supplied or not supplied.strip():
        raise HTTPException(422, "请核对并提供选区文字 / Confirm the selected transcript")
    return supplied.strip(), []


def write_clip(source: Path, target: Path, body: TrimRequest, sample: dict, config: Any) -> tuple:
    import soundfile as sf
    with sf.SoundFile(source) as src:
        rate = src.samplerate
        duration = src.frames / rate
        if not body.start_seconds < body.end_seconds <= duration + 1e-9:
            raise HTTPException(422, "区间超出音频 / Range outside sample")
        start, end = round(body.start_seconds * rate), round(body.end_seconds * rate)
        if end <= start or (start == 0 and end == src.frames):
            raise HTTPException(422, "请选择有效的部分区间 / Select a proper subrange")
        text, words = clip_text(sample, body.start_seconds, body.end_seconds, duration, body.transcript)
        for word in words:
            for field in ("start", "end"):
                tick = round((word[field] + body.start_seconds) * rate)
                word[field] = (tick - start) / rate
        subtype = src.subtype if src.subtype in ("PCM_16", "PCM_24", "PCM_32", "FLOAT", "DOUBLE") else "PCM_24"
        size = (end - start) * src.channels * {"PCM_16": 2, "PCM_24": 3, "DOUBLE": 8}.get(subtype, 4)
        if size + 4096 > min(config.max_upload_bytes, shutil.disk_usage(target.parent).free - config.min_free_disk_bytes):
            raise HTTPException(413, "裁剪文件超出空间限制 / Insufficient space for clip")
        src.seek(start)
        with sf.SoundFile(target, "x", rate, src.channels, format="WAV", subtype=subtype) as out:
            remaining = end - start
            while remaining:
                block = src.read(min(remaining, 16384))
                if not len(block):
                    raise ValueError("Incomplete sample")
                out.write(block)
                remaining -= len(block)
        with target.open("rb+") as saved:
            os.fsync(saved.fileno())
        return start / rate, (end - start) / rate, text, words


def save(api: Any, person: str, identifier: str, body: TrimRequest, key: str) -> tuple[dict, int]:
    config = api.settings
    fingerprint = digest([person, identifier, body.model_dump()])
    replacing = body.mode == "replace"
    if replacing and body.name is not None:
        raise HTTPException(422, "替换时保留名称 / Replacement keeps the name")
    with deletion_guard("voiceprint:" + identifier) as allowed:
        if not allowed:
            raise HTTPException(409, "样本正在使用，请稍后重试 / Sample busy")
        with db.connect() as conn:
            receipt = conn.execute("SELECT * FROM sample_trim_receipts WHERE key_hash=?", (key,)).fetchone()
        if receipt:
            result = db.get_voiceprint_sample(receipt["sample_id"])
            if receipt["fingerprint"] != fingerprint or not result or result["audio_revision"] != receipt["revision"]:
                raise HTTPException(409, "裁剪请求已变化 / Conflicting or obsolete trim")
            return result, 200
        sample = db.get_voiceprint_sample(identifier)
        if not sample or sample["person_id"] != person:
            raise HTTPException(404, "Voiceprint sample not found")
        if sample["state"] != "ready" or not sample["audio_path"] or sample["audio_revision"] != body.audio_revision:
            raise HTTPException(409, "样本已变化，请刷新 / Refresh the sample")
        source = audio_path(config, sample["audio_path"])
        if not source.is_file():
            raise HTTPException(404, "Sample audio unavailable")
        folder = (config.voiceprints_dir / person).resolve()
        if folder.parent != config.voiceprints_dir.resolve():
            raise HTTPException(409, "Unsafe sample directory")
        folder.mkdir(exist_ok=True)
        result_id = identifier if replacing else "sample_" + uuid.uuid4().hex[:16]
        revision = uuid.uuid4().hex
        target = folder / f"{result_id}-{revision}.wav"
        try:
            offset, duration, text, words = write_clip(source, target, body, sample, config)
            language = body.language or sample["language"]
            if (body.language or (not words and duration > reference_ranges.DEFAULT_SECONDS)) and language not in api.ALIGNER_LANGUAGES:
                raise HTTPException(422, "请选择对齐语种 / Choose an alignment language")
            now = db.utcnow()
            values = (str(target), duration, text, json.dumps(words, ensure_ascii=False), revision, language, now)
            with db.connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                current = conn.execute("SELECT * FROM voiceprint_samples WHERE id=?", (identifier,)).fetchone()
                if not current or current["audio_path"] != sample["audio_path"] or current["state"] != "ready":
                    raise HTTPException(409, "Sample changed")
                job = conn.execute("SELECT state,json_extract(request_json,'$.purpose') FROM jobs WHERE id=?",
                                   (current["source_job_id"],)).fetchone()
                if job and job[1] == "voiceprint_import" and job[0] != "succeeded":
                    raise HTTPException(409, "Sample import incomplete")
                if replacing:
                    conn.execute("""UPDATE voiceprint_samples SET audio_path=?,duration=?,transcript=?,words_json=?,
                        audio_revision=?,language=?,updated_at=?,trim_offset_seconds=trim_offset_seconds+?,
                        verification_json=NULL,embedding=NULL,embedding_error=NULL,embedding_model=NULL,error_message=NULL WHERE id=?""",
                                 (*values, offset, identifier))
                else:
                    name = db._available_sample_name(conn, person, body.name if body.name is not None else current["name"][:74] + " · 裁剪")
                    conn.execute("""INSERT INTO voiceprint_samples(audio_path,duration,transcript,words_json,
                        audio_revision,language,updated_at,created_at,id,person_id,state,name,name_key)
                        VALUES(?,?,?,?,?,?,?,?,?,?,'ready',?,?)""",
                                 (*values, now, result_id, person, name, db.person_name_key(name)))
                conn.execute("INSERT INTO sample_trim_receipts VALUES(?,?,?,?)", (key, fingerprint, result_id, revision))
                result = db._decode_voiceprint_sample(conn.execute("SELECT * FROM voiceprint_samples WHERE id=?", (result_id,)).fetchone())
                conn.execute("COMMIT")
        except Exception as exc:
            target.unlink(missing_ok=True)
            if isinstance(exc, sqlite3.IntegrityError):
                raise HTTPException(409, "Sample edit conflict") from exc
            if isinstance(exc, (ValueError, RuntimeError, OSError)):
                raise HTTPException(422, "无法保存选区 / Cannot save clip: " + type(exc).__name__) from exc
            raise
        if replacing:
            retire(source, sample["audio_path"])
        return result, 200 if replacing else 201


def retire(source: Path, original: str) -> None:
    import logging
    with db.connect() as conn:
        if conn.execute("SELECT 1 FROM voiceprint_samples WHERE audio_path=?", (original,)).fetchone():
            return
        # Older compatible speech jobs can still reference a library file directly.
        if conn.execute("""SELECT 1 FROM jobs WHERE kind='tts' AND
                        json_extract(request_json,'$.reference_audio_path')=? LIMIT 1""", (original,)).fetchone():
            return
    try:
        source.unlink(missing_ok=True)
        cache_path(source, source.parent / "waveforms").unlink(missing_ok=True)
    except OSError:
        logging.getLogger(__name__).warning("Retired sample still open", exc_info=True)
