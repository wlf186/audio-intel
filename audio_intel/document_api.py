from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
import zipfile
from bisect import bisect_right
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import quote

import psutil
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import document_store as store
from .document_text import FORMATS, digest
from .utils import atomic_json
from . import document_narration as narration


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    narration_options: narration.NarrationOptions | None = None
    segmentation_mode: Literal["auto", "length"] = "auto"
    target_section_chars: int = Field(10000, ge=1000, le=50000)


class DocumentLookup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(ge=0, strict=True)


def matching_import(db, size: int, sha: str):
    for row in db.execute("SELECT id,name,fingerprint FROM document_imports WHERE size_bytes=? ORDER BY (state='ready') DESC,created_at,id", (size,)):
        if row["fingerprint"] == digest([row["name"], sha]):
            return row["id"]
    return None


class DocumentImportResponse(BaseModel):
    id: str
    name: str
    state: Literal["queued", "running", "ready", "failed"]
    size_bytes: int
    metadata: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    replacement_required: bool = False
    created_at: str
    updated_at: str
    storage_bytes: int = 0


class DocumentSection(BaseModel):
    spoken_chars: int | None = None
    speakable: bool = True
    id: str
    index: int
    title: str
    start: int
    end: int
    char_count: int
    basis: str
    page_start: int | None = None
    page_end: int | None = None
    content_hash: str | None = None


class NoteRisk(BaseModel):
    section_id: str
    kind: Literal["note_reference", "note_body"]
    count: int
    chars: int
    offset: int = Field(description="First affected Unicode code point in the original text")


class DocumentPreview(BaseModel):
    has_technical_ranges: bool = Field(False, description="EPUB contains printed link destinations or production metadata.")
    note_risks: list[NoteRisk] = Field(default_factory=list, description=(
        "Spoken, unresolved EPUB notes per section. Aggregate selected sections only. "
        "Show a nonblocking hint at 5 markers or 500 note characters."))

    analysis_revision: str | None = None
    analysis_required: bool = False
    analysis_stale: bool = False
    narration_options: narration.NarrationOptions | None = None
    spoken_chars: int | None = None
    annotation_counts: dict[str, int] = Field(default_factory=dict)
    preview_revision: str
    segmentation_mode: Literal["auto", "length"]
    target_section_chars: int
    sections: list[DocumentSection]
    total_chars: int
    section_count: int
    title: str
    warnings: list[str]
    extraction_version: int | None = None
    diagnostics: list[dict[str, Any]] = Field(default_factory=list)


class DocumentText(BaseModel):
    technical_ranges: list[tuple[int, int]] = Field(default_factory=list, description=(
        "EPUB v9 技术文本范围，原文 Unicode 码点绝对偏移 [start,end) / "
        "Absolute Unicode ranges hidden in continuous reading and skipped when skip_enabled is true."))
    analysis_revision: str | None = None
    annotations: list[dict[str, Any]] = Field(default_factory=list)
    boundaries: list[dict[str, Any]] = Field(default_factory=list)
    source_format: str | None = None
    text: str
    start: int
    total_chars: int
    images: list[dict[str, Any]] = Field(default_factory=list)
    pages: list[dict[str, int]] = Field(default_factory=list)
    inline_styles: list[dict[str, Any]] = Field(default_factory=list)
    pdf_joins: list[int] | None = Field(None, description="PDF v10 连续阅读可省略的换行符绝对位置 / Absolute code-point offsets of soft line breaks in this PDF v10 window.")


class DocumentLocations(BaseModel):
    analysis_revision: str | None = None
    items: list[dict[str, Any]]


class DocumentExportSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    section_ids: list[str] = Field(min_length=1, description="重复此字段选取分段 / Repeat for each unique result.document.sections ID.")
    include_read_only: bool | None = Field(None, description="HTML 保留仅阅读资料，默认开启 / Include read-only sections in HTML (default true). Omit for MP3.")


class SelectedDocumentEstimate(BaseModel):
    original_bytes: int
    compact_bytes: int
    mp3_original_bytes: int
    mp3_compact_bytes: int
    read_only_count: int
    has_cover: bool


class DocumentEstimate(SelectedDocumentEstimate):
    chapters_bytes: int


def revision_for(document):
    return document.get("analysis_revision") or document["text_hash"]


def check_revision(document, expected):
    if expected is not None and expected != revision_for(document):
        raise HTTPException(409, "Document analysis changed; preview again / 文档分析已更新，请重新预览")


def preview_images(config, identifier, document):
    from .document_images import placements
    name = document.get("image_bundle", "")
    if not re.fullmatch(r"images-[a-f0-9]{64}\.zip", name):
        return None, []
    path = import_root(config, identifier) / name
    try:
        with zipfile.ZipFile(path) as bundle:
            return path, placements(bundle, document["text_hash"], len(document["text"]))
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile):
        return None, []


def semantic_window(document, start, limit, stop):
    text = document["text"]
    cap = min(stop, len(text), start+20000)
    target = min(start+limit, cap)
    if target == cap:
        return target
    boundaries = set(document.get("page_offsets", []))
    boundaries.update(b["offset"] for b in document.get("boundaries", []))
    boundaries.update(m.end()+start for m in re.finditer(r'\n+',text[start:cap]))
    floor = start + max(1, limit*3//4)
    near = min(cap, start+limit*5//4)
    ends = sorted((at for at in boundaries if floor <= at <= near), key=lambda at: abs(at-target))
    notes = [(a["start"], a["end"]) for a in document.get("annotations", [])
             if a["kind"] in ("note_body", "note_reference") and a["start"] <= cap and start < a["end"]]
    if not any(a < target < b for a,b in notes):
        ends.append(target)
    ends.extend(sorted({at for pair in notes for at in pair if start < at <= cap}, key=lambda at: abs(at-target)))
    return next((at for at in ends if not any(a < at < b for a,b in notes)), cap)


def diagnostics_for(document):
    result = {}
    for warning in document["warnings"]:
        english = warning.split(" / ", 1)[0]
        single = re.match(r'Page (\d+): (.+)', english)
        multiple = re.match(r'(.+) on PDF pages ([\d, ]+)$', english)
        if single:
            pages, message = [int(single[1])], single[2]
        elif multiple:
            pages, message = [int(value) for value in multiple[2].split(',')], multiple[1]
        else:
            pages, message = [], english
        description = message
        if pages and document.get('version') == 10 and ' / ' in warning:
            description += ' / ' + warning.split(' / ', 1)[1]
        group = result.setdefault(message, {"message": warning if not pages else description, "pages": [], "count": 0})
        group["pages"].extend(pages)
        group["count"] += len(pages) or 1
    return [{**group, "pages": sorted(set(group["pages"]))} for group in result.values()]


class JobDocumentSection(DocumentSection):
    job_id: str
    position: int
    start_offset: int
    end_offset: int
    state: Literal["pending", "generating", "complete"]
    retries: int
    missing_chunks: list[int] | None = None
    artifact: dict[str, Any] | None
    updated_at: str


class JobDocumentSections(BaseModel):
    items: list[JobDocumentSection]
    total: int
    offset: int
    limit: int


class SectionSummaryItem(BaseModel):
    id: str
    position: int
    title: str


class SectionSummaryAudio(BaseModel):
    id: str
    duration: float | None
    waveform: list[float] | None


class SectionSummaryGap(SectionSummaryItem):
    missing_chunks: list[int]


class JobSectionSummary(BaseModel):
    total: int
    generating_position: int | None
    completed: list[SectionSummaryItem]
    selected_audio: SectionSummaryAudio | None
    missing: list[SectionSummaryGap]


def public_import(config: Any, item: dict[str, Any]) -> dict[str, Any]:
    size = 0
    root = import_root(config, item["id"])
    for name in ("source" + item["suffix"], "parsed.json", "parse.log", *(path.name for path in root.glob("images-*.zip"))):
        try:
            size += (root / name).stat().st_size
        except FileNotFoundError:
            pass
    metadata = {k:v for k,v in (item.get("metadata") or {}).items() if k != "reanalysis_keys"}
    replacement_required = item.get("state") == "failed" and any(message in (item.get("error") or "") for message in (
        "Downloaded file is a web page, not an EPUB", "Invalid EPUB archive", "PDF requires an opening password",
        "PDF permissions restrict text reading",
    ))
    return {**item, "metadata": metadata, "storage_bytes": size, "replacement_required": replacement_required}


def validate_snapshot(config: Any, job_id: str) -> None:
    root = config.jobs_dir / job_id / "input"
    try:
        manifest = json.loads((root / "document.json").read_text(encoding="utf-8"))
        text = (root / "document.txt").read_text(encoding="utf-8")
        if any(not text[p["start"]:p["end"]].strip() for p in manifest["sections"]):
            raise HTTPException(422, "Document snapshot contains blank sections; preview the import and create a new job / 请重新预览文档并创建任务")
    except (OSError, ValueError, KeyError) as exc:
        raise HTTPException(409, "Document snapshot is unavailable") from exc


def capabilities(config: Any) -> dict[str, Any]:
    return {"supported": True, "contract_version": 1, "formats": sorted(s.lstrip(".") for s in FORMATS),
            "max_upload_bytes": min(config.max_document_bytes, config.max_upload_bytes),
            "max_total_chars": config.max_document_chars, "max_sections": config.max_document_sections,
            "default_target_section_chars": 10000, "min_target_section_chars": 1000, "max_target_section_chars": 50000,
            "narration": {"version": narration.VERSION, "skip_kinds": list(narration.KINDS), "defaults": narration.NarrationOptions().model_dump(), "reanalysis": True, "max_overrides": 1000, "offset_unit": "unicode_codepoint"},
            "segmentation_modes": ["auto", "length"], "audio_format": "mp3", "resume": True,
            "compact_download_modes": ["complete", "html_complete"], "download_modes": ["sections", "complete", "html_complete", "html_sections", "html_section"], "streaming_downloads": True, "batch_download_range": False}


def import_root(config: Any, identifier: str) -> Path:
    if not identifier or any(c not in "0123456789abcdef" for c in identifier):
        raise HTTPException(404, "Document import not found")
    return config.data_dir / "documents" / identifier


def load_document(config: Any, identifier: str) -> tuple[dict[str, Any], dict[str, Any]]:
    with store.import_files():
        record = store.get_import(identifier)
        if record is None:
            raise HTTPException(404, "Document import not found")
        if record["state"] != "ready":
            raise HTTPException(409, "Document parsing is not ready")
        try:
            parsed = json.loads((import_root(config, identifier) / "parsed.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise HTTPException(409, "Parsed document is unavailable; upload it again") from exc
    return record, parsed


def prepare(config: Any, identifier: str, revision: str, section_ids: list[str], mode: str, target: int, narration_options: narration.NarrationOptions | None = None) -> dict[str, Any]:
    record, parsed = load_document(config, identifier)
    try:
        preview = narration.preview(parsed, mode, target, config.max_document_sections, narration_options)
    except LookupError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if preview["preview_revision"] != revision:
        raise HTTPException(409, "Segmentation preview changed; review the document again")
    if not section_ids or len(section_ids) != len(set(section_ids)):
        raise HTTPException(422, "Choose unique document section IDs")
    chosen = set(section_ids)
    sections = [p for p in preview["sections"] if p["id"] in chosen]
    if len(sections) != len(chosen):
        raise HTTPException(422, "Unknown document section ID")
    if any(not p.get("speakable", True) for p in sections):
        raise HTTPException(422, "Selected section contains no speakable text / 所选章节没有可朗读正文")
    total = sum(p["char_count"] for p in sections)
    if not 0 < total <= config.max_document_chars:
        raise HTTPException(422, "Document text exceeds the configured limit")
    read_only_sections = []
    if all(p["id"] in chosen for p in preview["sections"] if p.get("speakable", True)):
        references = [(a["start"], a["end"]) for a in parsed.get("annotations", [])
                      if a["kind"] in narration.REFERENCE_KINDS or
                      (parsed.get("source_format") == "epub" and parsed.get("version", 0) >= 8
                       and a["kind"] == "note_body")]
        read_only_sections = [p for p in preview["sections"]
                              if not p.get("speakable", True)
                              and any(a < p["end"] and p["start"] < b for a, b in references)]
    return {"record": record, "parsed": parsed, "sections": sections, "read_only_sections": read_only_sections, "request": {
        "contract_version": 2 if preview.get("narration_options") else 1,
        "narration_options": preview.get("narration_options"), "analysis_revision": parsed.get("analysis_revision"),
        "import_id": identifier, "preview_revision": revision,
        "segmentation_mode": mode, "target_section_chars": target, "section_ids": [p["id"] for p in sections],
        "total_chars": total, "section_count": len(sections), "title": parsed["title"], "text_hash": parsed["text_hash"],
    }}


def snapshot(config: Any, job_id: str, prepared: dict[str, Any]) -> None:
    with store.import_files():
        root = config.jobs_dir / job_id / "input"
        root.mkdir(parents=True, exist_ok=True)
        (root / "document.txt").write_text(prepared["parsed"]["text"], encoding="utf-8")
        manifest = {"contract_version": prepared["request"]["contract_version"], "sections": prepared["sections"]}
        if read_only_sections := prepared.get("read_only_sections"):
            manifest["read_only_sections"] = read_only_sections
        if manifest["contract_version"] == 2:
            from .tts_text import split_text
            options = narration.NarrationOptions.model_validate(prepared["request"]["narration_options"])
            skipped = narration.skipped_ranges(prepared["parsed"], options)
            plans = {s["id"]: narration.chunks_for(prepared["parsed"], s, options, split_text, skipped=skipped)
                     for s in prepared["sections"]}
            if prepared["parsed"].get("technical_ranges"):
                manifest["technical_ranges"] = prepared["parsed"]["technical_ranges"]
            boundaries = {b["offset"]: b["kind"] for b in prepared["parsed"]["boundaries"]}
            for index, section in enumerate(prepared["sections"][:-1]):
                following = prepared["sections"][index+1]
                pause = 180
                if options.natural_pauses:
                    pause = 700 if following["start"] != section["end"] or boundaries.get(following["start"]) == "chapter" else 350 if boundaries.get(following["start"]) == "paragraph" else 180
                section["trailing_pause_ms"] = pause
            manifest.update(extraction_version=prepared['parsed'].get('version', 1), narration_version=prepared["parsed"]["narration_version"], headings=prepared['parsed'].get('headings', []), annotations=prepared["parsed"]["annotations"],
                            inline_styles=prepared["parsed"].get("inline_styles", []),
                            boundaries=prepared["parsed"]["boundaries"], narration_options=options.model_dump(), plans=plans)
            manifest["plan_hash"] = narration.digest([plans, manifest["sections"], manifest["narration_options"]])
            if 'pdf_joins' in prepared['parsed']:
                manifest.update(pdf_joins=prepared['parsed']['pdf_joins'], display_moves=prepared['parsed']['display_moves'])
        else:
            manifest["chunking_version"] = 2
        manifest.update(source_format=prepared["parsed"].get("source_format"),
                        source_language=prepared["parsed"].get("source_language"),
                        analysis_revision=prepared["parsed"].get("analysis_revision"),
                        page_offsets=prepared["parsed"].get("page_offsets", []))
        atomic_json(root / "document.json", manifest)
        record = prepared["record"]
        source_root = import_root(config, record["id"])
        if images := prepared["parsed"].get("image_bundle"):
            shutil.copyfile(source_root / images, root / "document-images.zip")
        shutil.copy2(source_root / ("source" + record["suffix"]), root / ("document-source" + record["suffix"]))


def _stop_process(identity: dict[str, Any] | None) -> None:
    if not identity:
        return
    try:
        process = psutil.Process(identity["pid"])
        if abs(process.create_time() - identity["created_at"]) > .01 or process.exe() != identity["executable"]:
            return
        from .worker import _terminate_process_tree, _terminate_remaining
        remaining = _terminate_process_tree(process.pid)
        while remaining:
            remaining = _terminate_remaining(remaining)
    except (psutil.NoSuchProcess, psutil.ZombieProcess):
        pass


from .background_wake import wait_for_work


class ImportManager:
    def __init__(self, config: Any) -> None:
        self.config = config
        self.wake = asyncio.Event()

    async def run(self) -> None:
        for item in await asyncio.to_thread(store.imports):
            if item["state"] == "running":
                await asyncio.to_thread(_stop_process, item.get("process"))
                store.update_import(item["id"], state="queued", process_json=None)
        while True:
            self.wake.clear()
            pending = await asyncio.to_thread(store.pending_import)
            if pending:
                await self.parse(pending)
            else:
                await wait_for_work(self.wake)

    async def parse(self, item: dict[str, Any]) -> None:
        root = import_root(self.config, item["id"])
        identity = None
        process = None
        media_output = root / "images.next.zip"
        try:
            media_output.unlink(missing_ok=True)
            with (root / "parse.log").open("wb") as log:
                command = [sys.executable, "-m", "audio_intel.document_store", str(root / ("source" + item["suffix"])),
                           "--max-chars", str(self.config.max_document_chars), "--archive-limit", str(self.config.document_archive_bytes),
                           "--output-name", "parsed.next.json"]
                if item["suffix"] in {".pdf", ".epub"}:
                    command.extend(("--media-output", str(media_output)))
                process = subprocess.Popen(command,
                    cwd=self.config.root, stdout=log, stderr=subprocess.STDOUT, start_new_session=os.name != "nt")
                probe = psutil.Process(process.pid)
                identity = {"pid": process.pid, "created_at": probe.create_time(), "executable": probe.exe()}
                store.update_import(item["id"], state="running", process_json=json.dumps(identity))
                start = asyncio.get_running_loop().time()
                while process.poll() is None:
                    if asyncio.get_running_loop().time() - start > self.config.document_parse_seconds:
                        raise RuntimeError("Document parsing timed out / 文档解析超时")
                    try:
                        rss = sum(p.memory_info().rss for p in [probe, *probe.children(recursive=True)])
                        if rss > self.config.document_parse_memory_bytes:
                            raise RuntimeError("Document parser memory limit exceeded / 文档解析超过内存限制")
                    except psutil.NoSuchProcess:
                        pass
                    await asyncio.sleep(.1)
            if process.returncode:
                with (root / "parse.log").open("rb") as log:
                    log.seek(max(0, log.seek(0, 2) - 2000))
                    lines = log.read().decode("utf-8", errors="replace").strip().splitlines()
                    raise RuntimeError(lines[-1] if lines else "Document parsing failed / 文档解析失败")
            parsed = json.loads((root / "parsed.next.json").read_text(encoding="utf-8"))
            if parsed["title"] == "source":
                parsed["title"] = Path(item["name"]).stem
            with store.import_files():
                if media_output.is_file():
                    from .document_images import bundle_digest
                    parsed["image_bundle"] = f"images-{bundle_digest(media_output)}.zip"
                    os.replace(media_output, root / parsed["image_bundle"])
                atomic_json(root / "parsed.json", parsed)
                for previous in root.glob("images-*.zip"):
                    if previous.name != parsed.get("image_bundle"):
                        try:
                            previous.unlink(missing_ok=True)
                        except PermissionError:
                            # A transient Windows reader can delay retirement.
                            pass
            metadata = {**(item.get("metadata") or {}), "title": parsed["title"], "total_chars": len(parsed["text"]), "warnings": parsed["warnings"], "analysis_revision": parsed.get("analysis_revision"), "narration_version": parsed.get("narration_version"), "reanalysis_error": None}
            store.update_import(item["id"], state="ready", metadata_json=json.dumps(metadata), error=None, process_json=None)
        except asyncio.CancelledError:
            await asyncio.to_thread(_stop_process, identity)
            store.update_import(item["id"], state="queued", process_json=None)
            raise
        except Exception as exc:
            await asyncio.to_thread(_stop_process, identity)
            if (root / "parsed.json").is_file() and item.get("metadata", {}).get("reanalysis_keys"):
                metadata = {**item["metadata"], "reanalysis_error": str(exc)[-2000:]}
                store.update_import(item["id"], state="ready", metadata_json=json.dumps(metadata), error=None, process_json=None)
            else:
                store.update_import(item["id"], state="failed", error=str(exc)[-2000:], process_json=None)
        finally:
            await asyncio.to_thread(_stop_process, identity)
            if process is not None:
                await asyncio.to_thread(process.wait)
            (root / "parsed.json.partial").unlink(missing_ok=True)
            (root / "parsed.next.json").unlink(missing_ok=True)
            (root / "parsed.next.json.partial").unlink(missing_ok=True)
            media_output.unlink(missing_ok=True)


def register(app: FastAPI, api: Any) -> None:
    config = api.settings
    manager = ImportManager(config)
    prior_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        async with prior_lifespan(application):
            task = asyncio.create_task(manager.run())
            try:
                yield
            finally:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
    app.router.lifespan_context = lifespan
    auth = Depends(api.require_api_key)
    responses = {**api.AUTH_RESPONSES, **api.VALIDATION_RESPONSE, **api.CONFLICT_RESPONSE, **api.NOT_FOUND_RESPONSE}

    @app.post("/api/v1/tts/document-imports/lookup", tags=[api.TTS_TAG], response_model=DocumentImportResponse | None,
              description=api.bilingual("按 SHA-256 和文件大小查找已上传的原件。", "Find a stored original by SHA-256 and byte size."),
              summary="按内容查找已有文档 / Find an existing document by content", responses=responses)
    def lookup_document(payload: DocumentLookup, _: None = auth):
        from .db import connect
        with connect() as db:
            identifier = matching_import(db, payload.size_bytes, payload.sha256)
        item = store.get_import(identifier) if identifier else None
        return public_import(config, item) if item else None

    # Same-key uploads serialize without retaining unbounded locks after completion.
    upload_locks: dict[str, tuple[asyncio.Lock, int]] = {}

    @app.post("/api/v1/tts/document-imports", status_code=202, tags=[api.TTS_TAG], response_model=DocumentImportResponse,
              responses={**responses, **api.IDEMPOTENCY_RESPONSES, **api.ADMISSION_RESPONSE, **api.TOO_LARGE_RESPONSE},
              openapi_extra={"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {
                  "type": "object", "required": ["file"], "additionalProperties": False,
                  "properties": {"file": {"type": "string", "format": "binary"}}}}}}},
              summary="导入文档 / Import a document", operation_id="importTtsDocument")
    async def upload(response: Response, request: Request,
                     idempotency_key: str | None = Header(None, alias="Idempotency-Key"), _: None = auth):
        from .document_upload import receive_document
        from .db import connect, utcnow
        api.ensure_service("tts")
        key = api.idempotency_key_hash(api.validate_idempotency_key(idempotency_key))
        lock, users = upload_locks.get(key, (asyncio.Lock(), 0))
        upload_locks[key] = lock, users + 1
        try:
            async with lock:
                with connect() as db:
                    existing = db.execute("SELECT id,fingerprint FROM document_imports WHERE key_hash=?", (key,)).fetchone()
                limit = min(config.max_document_bytes, config.max_upload_bytes)
                if existing:
                    name, _, _, sha = await receive_document(request, None, limit)
                    if digest([name, sha]) != existing["fingerprint"]:
                        raise HTTPException(409, "Idempotency-Key was already used with a different document")
                    item = store.get_import(existing["id"])
                    if item is None:
                        raise HTTPException(409, "Document import was deleted; upload with a new key")
                    response.status_code = 200
                    response.headers["Idempotency-Replayed"] = "true"
                    return public_import(config, item)
                decision = await app.state.admission.reserve_upload(limit)
                if not decision.accepted:
                    raise api.admission_problem(decision, "tts")
                identifier = uuid.uuid4().hex
                root = import_root(config, identifier)
                try:
                    name, suffix, size, sha = await receive_document(request, root / "source.partial", limit)
                    (root / "source.partial").replace(root / ("source" + suffix))
                    with connect() as db:
                        db.execute("BEGIN IMMEDIATE")
                        duplicate = matching_import(db, size, sha)
                        if duplicate:
                            raise api.ApiProblem(409, "document_exists", "Document already exists / 文档已存在", extras={"import_id": duplicate})
                        db.execute("""INSERT INTO document_imports(id,name,suffix,state,key_hash,fingerprint,size_bytes,created_at,updated_at)
                            VALUES(?,?,?,'queued',?,?,?,?,?)""", (identifier, name, suffix, key, digest([name, sha]), size, utcnow(), utcnow()))
                        db.execute("COMMIT")
                    manager.wake.set()
                    return public_import(config, store.get_import(identifier))
                except BaseException:
                    shutil.rmtree(root, ignore_errors=True)
                    raise
                finally:
                    import anyio
                    with anyio.CancelScope(shield=True):
                        await app.state.admission.release_upload(decision.reserved_bytes)
        finally:
            _, users = upload_locks[key]
            if users == 1:
                del upload_locks[key]
            else:
                upload_locks[key] = lock, users - 1

    @app.post("/api/v1/tts/document-imports/{identifier}/retry", status_code=202, tags=[api.TTS_TAG],
              response_model=DocumentImportResponse, responses={**responses, **api.ADMISSION_RESPONSE},
              summary="重新解析失败文档 / Retry failed document parsing", operation_id="retryTtsDocumentImport")
    async def retry_import(identifier: str, _: None = auth):
        from .db import connect, utcnow
        api.ensure_service("tts")
        item = store.get_import(identifier)
        if item is None:
            raise HTTPException(404, "Document import not found")
        if item["state"] != "failed":
            raise HTTPException(409, "Only failed document imports can be retried")
        decision = await app.state.admission.reserve_upload(0)
        if not decision.accepted:
            raise api.admission_problem(decision, "tts")
        try:
            with store.import_files(), connect() as db:
                db.execute("BEGIN IMMEDIATE")
                if not (import_root(config, identifier) / ("source" + item["suffix"])).is_file():
                    raise HTTPException(409, "Document source is missing; upload the file again")
                changed = db.execute("UPDATE document_imports SET state='queued',error=NULL,process_json=NULL,updated_at=? WHERE id=? AND state='failed'", (utcnow(), identifier)).rowcount
                if not changed:
                    raise HTTPException(409, "Document import is no longer failed")
                db.execute("COMMIT")
            manager.wake.set()
            return public_import(config, store.get_import(identifier))
        finally:
            import anyio
            with anyio.CancelScope(shield=True):
                await app.state.admission.release_upload()

    @app.post("/api/v1/tts/document-imports/{identifier}/reanalyze", status_code=202, tags=[api.TTS_TAG],
              response_model=DocumentImportResponse, responses={**responses, **api.IDEMPOTENCY_RESPONSES, **api.ADMISSION_RESPONSE},
              description="复用保留的源文件重新分析；失败保留上次解析，已有任务不变。需要 Idempotency-Key，重放返回 200。\n\n**English:** Reanalyze the retained source. Failure preserves the previous parse; existing jobs are unchanged. Requires Idempotency-Key; replay returns 200.",
              summary="重新分析已保留文档 / Reanalyze a retained document", operation_id="reanalyzeTtsDocumentImport")
    async def reanalyze(identifier: str, response: Response,
                        idempotency_key: str = Header(..., alias="Idempotency-Key"), _: None = auth):
        from .db import connect, utcnow
        api.ensure_service("tts")
        key = api.idempotency_key_hash(api.validate_idempotency_key(idempotency_key))
        decision = await app.state.admission.reserve_upload(0)
        if not decision.accepted:
            raise api.admission_problem(decision, "tts")
        try:
            with store.import_files(), connect() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT * FROM document_imports WHERE id=?", (identifier,)).fetchone()
                if row is None:
                    raise HTTPException(404, "Document import not found")
                metadata = json.loads(row["metadata_json"] or '{}')
                keys = metadata.setdefault("reanalysis_keys", [])
                if key in keys:
                    response.status_code = 200
                    response.headers["Idempotency-Replayed"] = "true"
                else:
                    if row["state"] != "ready":
                        raise HTTPException(409, "Document parsing is already active or failed")
                    if not (import_root(config, identifier) / ("source" + row["suffix"])).is_file():
                        raise HTTPException(409, "Document source is missing; upload again")
                    keys.append(key)
                    metadata["reanalysis_error"] = None
                    db.execute("UPDATE document_imports SET state='queued',metadata_json=?,error=NULL,updated_at=? WHERE id=?",
                               (json.dumps(metadata), utcnow(), identifier))
                db.execute("COMMIT")
            manager.wake.set()
            return public_import(config, store.get_import(identifier))
        finally:
            import anyio
            with anyio.CancelScope(shield=True):
                await app.state.admission.release_upload()

    @app.get("/api/v1/tts/document-imports", tags=[api.TTS_TAG], response_model=list[DocumentImportResponse], responses=responses)
    def list_imports(offset: int = Query(0, ge=0), limit: int | None = Query(None, ge=1, le=100),
                     q: str = Query("", max_length=200), state: Literal["queued", "running", "ready", "failed"] | None = None,
                     suffix: str | None = Query(None, max_length=12), _: None = auth):
        if suffix is not None and suffix not in FORMATS:
            raise HTTPException(422, "Unsupported document format")
        return [public_import(config, item) for item in store.imports(offset, limit, query=q.strip(), state=state, suffix=suffix)]

    @app.get("/api/v1/tts/document-imports/{identifier}", tags=[api.TTS_TAG], response_model=DocumentImportResponse, responses=responses)
    def get_import(identifier: str, _: None = auth):
        item = store.get_import(identifier)
        if item is None:
            raise HTTPException(404, "Document import not found")
        return public_import(config, item)

    @app.delete("/api/v1/tts/document-imports/{identifier}", status_code=204, tags=[api.TTS_TAG], responses=responses)
    def delete_import(identifier: str, _: None = auth):
        from .db import connect
        with store.import_files(deleting=True), connect() as db:
            db.execute("BEGIN IMMEDIATE")
            item = db.execute("SELECT state FROM document_imports WHERE id=?", (identifier,)).fetchone()
            if item is None:
                raise HTTPException(404, "Document import not found")
            if item["state"] in {"running", "queued"}:
                raise HTTPException(409, "Document import is active")
            root = import_root(config, identifier)
            if root.exists():
                shutil.rmtree(root)
            db.execute("DELETE FROM document_imports WHERE id=?", (identifier,))
            db.execute("COMMIT")
        return Response(status_code=204)

    @app.post("/api/v1/tts/document-imports/{identifier}/preview", tags=[api.TTS_TAG], response_model=DocumentPreview, responses=responses)
    def preview(identifier: str, payload: PreviewRequest, _: None = auth) -> dict[str, Any]:
        _, document = load_document(config, identifier)
        try:
            result = narration.preview(document, payload.segmentation_mode, payload.target_section_chars, config.max_document_sections, payload.narration_options)
        except LookupError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        for section in result["sections"]:
            value = document["text"][section["start"]:section["end"]]
            section["content_hash"] = hashlib.sha256(value.encode()).hexdigest()
        return {**result, "title": document["title"], "warnings": document["warnings"],
                "has_technical_ranges": bool(document.get("technical_ranges")),
                "note_risks": narration.preview_note_risks(document, result),
                "extraction_version": document.get("version"), "diagnostics": diagnostics_for(document)}

    @app.get("/api/v1/tts/document-imports/{identifier}/text", tags=[api.TTS_TAG], response_model=DocumentText, responses=responses)
    def text(identifier: str, start: int = Query(0, ge=0), limit: int = Query(4000, ge=1, le=20000),
             semantic: bool = False, stop: int | None = Query(None, ge=0),
             revision: str | None = Query(None, max_length=64), _: None = auth) -> dict[str, Any]:
        _, document = load_document(config, identifier)
        check_revision(document, revision)
        if stop is not None and stop < start:
            raise HTTPException(422, "Window end precedes its start")
        length = len(document["text"])
        end = semantic_window(document, start, limit, stop if stop is not None else length) if semantic else start+limit
        offsets = document.get("page_offsets", [])
        pages = [{"number": i+1, "start": a, "end": b} for i,(a,b) in
                 enumerate(zip(offsets, [*offsets[1:],length])) if a < end and start < b]
        _, figures = preview_images(config, identifier, document)
        images = [{**item, "page": bisect_right(offsets, item["offset"]) or None,
                   "url": f"/api/v1/tts/document-imports/{identifier}/images/{item['name']}?revision={revision_for(document)}"}
                  for item in figures if start <= item["offset"] < end or start < end == length == item["offset"]]
        return {"text": document["text"][start:end], "start": start, "total_chars": length,
                "analysis_revision": document.get("analysis_revision"), "source_format": document.get("source_format"),
                "technical_ranges": [(a, b) for a,b in document.get("technical_ranges", []) if a < end and start < b],
                "annotations": [a for a in document.get("annotations", []) if a["end"] > start and a["start"] < end],
                "inline_styles": [a for a in document.get("inline_styles", []) if a["end"] > start and a["start"] < end],
                "boundaries": [b for b in document.get("boundaries", []) if start <= b["offset"] < end],
                "pdf_joins": ([at for at in document["pdf_joins"] if start <= at < end]
                              if "pdf_joins" in document else None),
                "pages": pages, "images": images}

    @app.get("/api/v1/tts/document-imports/{identifier}/images/{name}", tags=[api.TTS_TAG], responses=responses,
             summary="读取当前文档分析的图片 / Read an image from the current analysis")
    def document_image(identifier: str, name: str, revision: str = Query(max_length=64), _: None = auth):
        _, document = load_document(config, identifier)
        check_revision(document, revision)
        path, figures = preview_images(config, identifier, document)
        if path is None or not any(item["name"] == name for item in figures):
            raise HTTPException(404, "Document image not found")
        try:
            with zipfile.ZipFile(path) as bundle:
                data = bundle.read(name)
        except (OSError, KeyError, zipfile.BadZipFile) as exc:
            raise HTTPException(404, "Document image is unavailable") from exc
        return Response(data, media_type="image/png" if name.endswith(".png") else "image/jpeg",
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})

    @app.get("/api/v1/tts/document-imports/{identifier}/locations", tags=[api.TTS_TAG],
             response_model=DocumentLocations, responses=responses)
    def locations(identifier: str, q: str = Query(min_length=1, max_length=100),
                  kind: Literal["text", "heading", "page"] = "text", revision: str | None = Query(None, max_length=64),
                  _: None = auth):
        from itertools import islice
        _, document = load_document(config, identifier)
        check_revision(document, revision)
        source = document["text"]
        offsets = document.get("page_offsets", [])
        query = q.strip()
        matches = ()
        if kind == "page" and query.isdecimal() and 1 <= int(query) <= len(offsets):
            offset = offsets[int(query)-1]
            matches = ((offset, source[offset:offset+100]),)
        elif kind == "heading" and query:
            matches = ((h["offset"], h["title"]) for h in document["headings"] if query.casefold() in h["title"].casefold())
        elif kind == "text" and query:
            matches = ((m.start(), source[max(0, m.start()-36):m.end()+70])
                       for m in re.finditer(re.escape(query), source, re.I))
        return {"analysis_revision": document.get("analysis_revision"), "items": [
            {"offset": at, "label": " ".join(label.split()), "page": bisect_right(offsets, at) or None}
            for at,label in islice(matches, 30)]}

    @app.get("/api/v1/jobs/{job_id}/document/sections", tags=[api.TTS_TAG], response_model=JobDocumentSections, responses=responses)
    def job_sections(job_id: str, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), _: None = auth) -> dict[str, Any]:
        job = api.job_or_404(job_id)
        if job["request"].get("purpose") != "tts_document":
            raise HTTPException(404, "Not a document job")
        checkpoints = {p["id"]: p for p in store.sections(job_id)}
        try:
            manifest = json.loads((config.jobs_dir / job_id / "input/document.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise HTTPException(409, "Document snapshot is unavailable") from exc
        items = []
        for position, section in enumerate(manifest["sections"][offset:offset+limit], offset+1):
            checkpoint = checkpoints.get(section["id"], {})
            missing = None
            report = config.jobs_dir / job_id / "document-cache" / (section["id"] + ".gaps.json")
            if checkpoint.get("state") != "complete":
                try:
                    missing = json.loads(report.read_text(encoding="utf-8"))
                except FileNotFoundError:
                    pass
            items.append({"missing_chunks": missing, **section, "job_id": job_id, "position": position,
                "start_offset": section["start"], "end_offset": section["end"],
                "state": checkpoint.get("state", "pending"), "retries": checkpoint.get("retries", 0),
                "artifact": checkpoint.get("artifact"), "updated_at": checkpoint.get("updated_at", job["created_at"])})
        return {"items": items, "total": len(manifest["sections"]), "offset": offset, "limit": limit}

    @app.get("/api/v1/jobs/{job_id}/document/section-summary", tags=[api.TTS_TAG],
             response_model=JobSectionSummary, responses=responses, operation_id="getDocumentSectionSummary",
             summary="读取文档分段试听进度 / Read document section playback progress")
    def job_section_summary(job_id: str, section_id: str | None = None, _: None = auth) -> dict[str, Any]:
        summary = store.section_summary(job_id, section_id)
        if summary is None:
            raise HTTPException(404, "Document job not found")
        cache = config.jobs_dir / job_id / "document-cache"
        missing = []
        incomplete = {row["id"]: row for row in summary.pop("incomplete")}
        if incomplete:
            for report in cache.glob("*.gaps.json"):
                row = incomplete.get(report.name.removesuffix(".gaps.json"))
                if row is None:
                    continue
                try:
                    chunks = json.loads(report.read_text(encoding="utf-8"))
                except FileNotFoundError:
                    continue
                if chunks:
                    missing.append({"id": row["id"], "position": row["position"], "title": row["title"],
                                    "missing_chunks": chunks})
        summary["missing"] = sorted(missing, key=lambda item: item["position"])
        return summary

    @app.get("/api/v1/jobs/{job_id}/document/sections/{section_id}/audio", tags=[api.TTS_TAG],
             response_class=FileResponse, operation_id="downloadDocumentSectionAudio", summary="播放或下载已完成章节 / Play or download a completed section",
             responses={200: {"content": {"audio/mpeg": {}}}, 206: {"description": "MP3 byte range"}})
    def section_audio(job_id: str, section_id: str, _: None = auth):
        job = api.job_or_404(job_id)
        if job["request"].get("purpose") != "tts_document":
            raise HTTPException(404, "Document job not found")
        section = next((s for s in store.sections(job_id) if s["id"] == section_id), None)
        if not section or section["state"] != "complete" or not section.get("artifact"):
            raise HTTPException(404, "Completed section not found")
        artifact = section["artifact"]
        path = Path(artifact["path"]).resolve()
        if path.parent != (config.jobs_dir / job_id / "output").resolve() or not path.is_file() or path.stat().st_size != artifact["size_bytes"]:
            raise HTTPException(404, "Section audio unavailable")
        from .document_download import reader_lease

        class ChapterResponse(FileResponse):
            async def __call__(self, scope, receive, send):
                try:
                    with reader_lease(job_id):
                        await super().__call__(scope, receive, send)
                except FileNotFoundError as exc:
                    raise HTTPException(404, "Section audio unavailable") from exc

        return ChapterResponse(path, media_type="audio/mpeg", filename=artifact["name"])

    export_limits = (config.max_document_chars, config.document_archive_bytes)
    export_responses = {**responses, **api.TOO_LARGE_RESPONSE}

    def export_job(job_id: str) -> dict:
        job = api.job_or_404(job_id)
        if job["request"].get("purpose") != "tts_document" or job["state"] != "succeeded":
            raise HTTPException(409, "Document synthesis has not completed")
        return job

    def export_sections(job: dict, selection: DocumentExportSelection | None, section_id: str | None = None) -> list[dict]:
        document = (job.get("result") or {}).get("document")
        sections = document.get("sections") if document else None
        if not sections:
            raise HTTPException(409, "Document sections unavailable")
        if section_id is not None:
            sections = [s for s in sections if s["id"] == section_id]
            if not sections:
                raise HTTPException(404, "Unknown document section")
        elif selection is not None:
            chosen = set(selection.section_ids)
            if len(chosen) != len(selection.section_ids) or not chosen:
                raise HTTPException(422, "Choose unique document section IDs")
            # Only the frozen result owns the order, IDs and artifact names.
            sections = [s for s in sections if s["id"] in chosen]
            if len(sections) != len(chosen):
                raise HTTPException(422, "Choose only synthesized document sections")
        return sections

    def artifact_paths(job: dict, sections: list[dict]) -> list[tuple[str, Path]]:
        directory = (config.jobs_dir / job["id"] / "output").resolve()
        files = []
        artifacts = {a["name"]: a for a in job["result"]["artifacts"]}
        for section in sections:
            artifact = artifacts.get(section["artifact_name"])
            if not artifact:
                raise HTTPException(404, "Document audio is missing")
            path = Path(artifact["path"]).resolve()
            if directory not in path.parents or not path.is_file() or path.stat().st_size != artifact["size_bytes"]:
                raise HTTPException(404, "Document audio is missing or changed")
            files.append((artifact["name"], path))
        return files

    def open_book(job: dict, sections: list[dict], files: list[tuple[str, Path]],
                  selection: DocumentExportSelection | None, section_id: str | None = None):
        from .audiobook import Book
        return Book(job, config.jobs_dir / job["id"], files, section_id, export_limits,
                    sections=sections, include_read_only=selection is None or selection.include_read_only is not False)

    def estimate(job_id: str, locale: str, selection: DocumentExportSelection | None = None) -> dict:
        from .document_download import reader_lease
        job = export_job(job_id)
        sections = export_sections(job, selection)
        try:
            with reader_lease(job_id):
                book = open_book(job, sections, artifact_paths(job, sections), selection)
                return book.estimate(locale=locale, include_zip=selection is None)
        except (OSError, ValueError) as exc:
            raise HTTPException(409, "Document snapshot unavailable") from exc

    @app.get("/api/v1/jobs/{job_id}/document/estimate", tags=[api.TTS_TAG], response_model=DocumentEstimate, responses=responses)
    def document_estimate(job_id: str, request: Request, locale: Literal["zh-CN", "en"] = "zh-CN", _: None = auth):
        if {"section_ids", "include_read_only"}.intersection(request.query_params):
            raise HTTPException(422, "Use POST to estimate a selection")
        return estimate(job_id, locale)

    @app.post("/api/v1/jobs/{job_id}/document/estimate", tags=[api.TTS_TAG],
              response_model=SelectedDocumentEstimate, responses=export_responses)
    def selected_estimate(job_id: str, selection: Annotated[DocumentExportSelection, Form()],
                          locale: Literal["zh-CN", "en"] = "zh-CN", _: None = auth):
        return estimate(job_id, locale, selection)

    formats = {"text/html": {"schema": {"type": "string"}},
               "audio/mpeg": {"schema": {"type": "string", "format": "binary"}}}

    @app.post("/api/v1/jobs/{job_id}/document/download", tags=[api.TTS_TAG], response_class=StreamingResponse,
              responses={**export_responses, **api.ADMISSION_RESPONSE,
                         200: {"description": "Merged selection", "content": formats}})
    async def download_selected(job_id: str, mode: Literal["complete", "html_complete"],
                                selection: Annotated[DocumentExportSelection, Form()],
                                quality: Literal["original", "compact"] = "original",
                                locale: Literal["zh-CN", "en"] = "zh-CN", _: None = auth):
        if mode == "complete" and selection.include_read_only is not None:
            raise HTTPException(422, "include_read_only applies only to HTML")
        return await stream_export(job_id, mode, quality, locale, selection=selection)

    @app.get("/api/v1/jobs/{job_id}/document/download", tags=[api.TTS_TAG], response_class=StreamingResponse,
              responses={**responses, **api.ADMISSION_RESPONSE, 200: {
                  "description": "Streaming audio or independent audiobook HTML downloads",
                  "content": {**formats, "application/zip": {"schema": {"type": "string", "format": "binary"}}}}})
    async def download(
        job_id: str,
        request: Request,
        mode: Annotated[Literal["sections", "complete", "html_complete", "html_sections", "html_section", "reader"],
                        Query(description="下载或在线阅读 / MP3 ZIP (sections), complete MP3, standalone book (html_complete), chapter HTML ZIP (html_sections), standalone chapter (html_section), or online reader.")],
        section_id: Annotated[str | None, Query(description="单章 ID / Required only for html_section. Use the id from result.document.sections.")] = None,
        quality: Literal["original", "compact"] = "original",
        locale: Literal["zh-CN", "en"] = "zh-CN",
        _: None = auth,
    ):
        if {"section_ids", "include_read_only"}.intersection(request.query_params):
            raise HTTPException(422, "Use POST to download a selection")
        if (mode == "html_section") != (section_id is not None):
            raise HTTPException(422, "Only html_section requires section_id")
        if quality == "compact" and mode not in {"complete", "html_complete"}:
            raise HTTPException(422, "Compact quality is available for complete MP3 and HTML downloads")
        return await stream_export(job_id, mode, quality, locale, section_id=section_id)

    async def stream_export(job_id: str, mode: str, quality: str, locale: str, *,
                            selection: DocumentExportSelection | None = None, section_id: str | None = None):
        from .document_download import compact_mp3, lease, zip_stream, mp3_stream, validate_mp3
        job = await run_in_threadpool(export_job, job_id)
        guard = lease(job_id, config.max_document_downloads)
        try:
            guard.__enter__()
        except RuntimeError as exc:
            raise HTTPException(429, str(exc), headers={"Retry-After": "5"}) from exc
        try:
            sections = export_sections(job, selection, section_id)
            files = await run_in_threadpool(artifact_paths, job, sections)
            zipped = mode in {"sections", "html_sections"}
            partial = len(sections) != len(job["result"]["document"]["sections"])
            media_type = "application/zip" if zipped else "audio/mpeg"
            filename = api.safe_filename(job["display_name"]) + (".zip" if zipped else ".mp3")
            if mode == "sections":
                iterator = zip_stream(files)
            elif mode == "complete":
                from .book_art import album_cover
                from .document_metadata import tags
                try:
                    await run_in_threadpool(validate_mp3, files)
                except (ValueError, OSError) as exc:
                    raise HTTPException(409, "Document audio is invalid or incompatible") from exc
                jpeg = await run_in_threadpool(album_cover, config.jobs_dir / job_id,
                                               job["request"]["document"]["text_hash"], export_limits)
                metadata = tags(job["request"], job["request"]["document"]["title"] + " · 完整音频")
                encoder = compact_mp3 if quality == "compact" else mp3_stream
                iterator = encoder(files, metadata, cover_jpeg=jpeg)
            else:
                try:
                    book = await run_in_threadpool(open_book, job, sections, files, selection, section_id)
                except (OSError, ValueError) as exc:
                    raise HTTPException(409, "Document snapshot unavailable") from exc
                partial = book.reading_id != book.id
                iterator = book.archive(locale=locale) if zipped else book.html(
                    book.sections, online=mode=="reader", single=section_id is not None, compact=quality=="compact", locale=locale)
                media_type = "application/zip" if zipped else "text/html"
                filename = (Path(files[0][0]).with_suffix(".html").name if section_id is not None else
                            api.safe_filename(book.title) + ("-HTML.zip" if zipped else ".html"))

            if selection and partial:
                filename = Path(filename).stem + "-selected" + Path(filename).suffix
            if quality == "compact":
                filename = Path(filename).stem + "-lite" + Path(filename).suffix

            def next_chunk():
                return next(iterator, None)

            async def body():
                try:
                    while True:
                        chunk = await run_in_threadpool(next_chunk)
                        if chunk is None:
                            break
                        yield chunk
                finally:
                    # A shield ensures cancellation cannot skip generator/handle cleanup.
                    import anyio
                    with anyio.CancelScope(shield=True):
                        try:
                            await run_in_threadpool(iterator.close)
                        finally:
                            guard.__exit__(None, None, None)
            return StreamingResponse(body(), media_type=media_type,
                headers={"Content-Disposition": ("inline" if mode=="reader" else "attachment") + "; filename*=UTF-8''" + quote(filename), "Cache-Control": "no-store", "Accept-Ranges": "none", "X-Accel-Buffering": "no"})
        except BaseException:
            guard.__exit__(None, None, None)
            raise


def enrich_document_docs(schema: dict[str, Any]) -> None:
    descriptions = {
        ("/api/v1/tts/document-imports/{identifier}/retry", "post"): ("重试失败解析，复用源文件并检查准入，不要求幂等键。", "Retry a failed import using its persisted source and the same admission limits. Returns 202 or 409 when no longer failed; no Idempotency-Key is required."),
        ("/api/v1/tts/document-imports", "post"): ("上传文档并异步解析，不占用 GPU。需要 Idempotency-Key，首次返回 202，同内容重放返回 200。", "Upload EPUB, TXT, text PDF, Markdown, DOCX, XLSX or PPTX for asynchronous offline parsing without GPU use. Idempotency-Key is required: first acceptance is 202, identical replay is 200, conflict is 409. Poll the import, then request a segmentation preview."),
        ("/api/v1/tts/document-imports", "get"): ("按文件名、解析状态或格式筛选导入记录。筛选在分页前生效。", "Filter all imports by filename substring, state or format before pagination."),
        ("/api/v1/tts/document-imports/{identifier}", "get"): ("查询解析状态与警告。", "Poll queued, running, ready or failed parsing status and extraction warnings."),
        ("/api/v1/tts/document-imports/{identifier}", "delete"): ("删除非活动导入及其文件，已提交任务保留独立快照。", "Delete an inactive import and its files. Submitted jobs keep independent source snapshots; active imports return 409."),
        ("/api/v1/tts/document-imports/{identifier}/preview", "post"): ("按结构或目标字数切分；结构模式的目标字数仅用于无可靠结构的正文或章前内容。返回版本、分段偏移、EPUB 技术文本标志 has_technical_ranges 和按选段汇总用的注释提示 note_risks，不包含全文。", "Choose auto or length segmentation with a 1000–50000 character target. In auto mode the target is a fallback for unstructured text or a preface, not a cap on structural chapters. Returns immutable preview revision, section IDs, offsets, character counts and boundary basis. Concatenating sections reproduces canonical spoken text. has_technical_ranges signals EPUB technical text. Aggregate note_risks over selected sections for optional EPUB narration hints."),
        ("/api/v1/tts/document-imports/{identifier}/text", "get"): ("按 Unicode 码点读取正文、插图位置和物理页码。技术文本范围 technical_ranges 保留原始偏移，连续阅读隐藏这些范围。语义窗口最多 20000 字符。", "Read canonical text, illustration placements and physical pages by Unicode code-point offset. Hide technical_ranges in continuous reading. Verified references provide target_start and target_end. Semantic windows are bounded to 20,000 characters and prefer complete notes. An outdated revision returns 409."),
        ("/api/v1/tts/document-imports/{identifier}/images/{name}", "get"): ("读取当前解析快照中保存的图片，要求匹配修订号。", "Read a retained image for the requested analysis revision. Unknown image names return 404. An outdated revision returns 409."),
        ("/api/v1/tts/document-imports/{identifier}/locations", "get"): ("按正文、标题或物理页码定位。", "Locate text, headings or a one-based physical PDF page. Returns at most 30 Unicode code-point offsets."),
        ("/api/v1/jobs/{job_id}/document/estimate", "post"): (
            "按勾选的分段估算整本 HTML、MP3 下载大小。仅阅读资料默认保留。",
            "Estimate HTML and MP3 sizes for a custom selection. The read_only_count describes available reference sections. Chapter ZIP estimates are only included in GET."),
        ("/api/v1/jobs/{job_id}/document/download", "post"): (
            "按原书顺序流式合并已选分段，原版和轻量版均支持。仅阅读资料开关只适用于 HTML。",
            "Stream the selected sections in original order without resynthesis. Use complete for MP3 or html_complete for offline HTML. Both support quality=compact. Omit include_read_only for MP3. The same download limits and retry behavior as GET apply."),
        ("/api/v1/jobs/{job_id}/document/estimate", "get"): ("估算整本 HTML、MP3 和分章 HTML ZIP 大小。", "Estimate whole-book HTML, MP3 and chapter HTML ZIP sizes, including applicable cover art. Returns availability of cover art and read-only sections."),
        ("/api/v1/tts/document-jobs", "post"): ("提交文档分段 TTS，共享现有队列及音色能力。完成段持久化为 MP3，重试时保留。", "Submit document_import_id, preview_revision and unique section_ids with the preview segmentation settings. One shared model, language, device and voice configuration; existing voice capabilities apply. Reject undeclared fields. MP3 only; completed sections persist across manual retry. Requires Idempotency-Key (202/200/409) and normal queue/disk admission (429). Full text is snapshotted on disk rather than request JSON."),
        ("/api/v1/jobs/{job_id}/document/sections/{section_id}/audio", "get"): ("通过已完成的章节检查点读取 MP3，支持字节范围。", "Stream a committed chapter MP3, including while the rest of the book is running or awaiting recovery. Supports Range."),
        ("/api/v1/jobs/{job_id}/document/section-summary", "get"): (
            "按任务顺序返回可试听分段、当前生成位置及待补片段。section_id 可选，省略时返回首个可试听分段的媒体元数据。",
            "Return playable sections in task order, the generating position and gaps. Optional section_id selects audio metadata, defaulting to the first playable section."),
        ("/api/v1/jobs/{job_id}/document/sections", "get"): ("分页查看分段检查点及完成状态。", "Read paginated section checkpoints, including pending/generating/complete state, retry count and completed artifact metadata."),
        ("/api/v1/jobs/{job_id}/document/download", "get"): ("按需流式下载 MP3、有声书 HTML 或各自的分段 ZIP。HTML 在原位嵌入已保存的 EPUB 和 PDF 插图。reader 在线阅读，html_section 需 section_id。", "Stream ZIP64 sections, complete MP3, self-contained HTML or a ZIP of independent section HTML files. HTML embeds retained EPUB and PDF images in reading order. Mode reader opens an inline audiobook; html_section requires section_id. Use quality=compact for 32 kbps MP3 in complete and html_complete. On-demand CPU transcoding with no stored export. Batch downloads do not support Range; restart interrupted batch downloads from the beginning. Individual MP3 artifacts support Range. Bounded backpressure, download concurrency admission (429), disconnect cleanup and purge exclusion apply."),
    }
    for (path, method), (zh, en) in descriptions.items():
        operation = schema["paths"][path][method]
        operation["description"] = zh + "\n\n**English:** " + en
        if path.endswith(("/document/download", "/document/estimate")):
            operation["description"] += (
                "\n\n识别到的原封面独立于分段选择，整本 HTML 显示封面和网页图标，整本 MP3 内嵌专辑封面。"
                "\n\n**English:** A verified cover is independent of selection. Whole HTML shows it before the title and as a favicon. Complete MP3 includes front-cover artwork (APIC)."
            )
            if method == "post":
                operation["description"] += (
                    "\n\n表单中重复传递 section_ids，至少一个，不能重复。include_read_only 默认 true。"
                    "\n\n**English:** Repeat section_ids in a URL-encoded form (maximum 1 MiB). Supply one or more unique result.document.sections IDs. "
                    "Read-only materials are included in HTML by default. No Idempotency-Key is required."
                )
                form = operation["requestBody"]["content"]["application/x-www-form-urlencoded"]
                form["encoding"] = {"section_ids": {"style": "form", "explode": True}}
                form["example"] = {"section_ids": ["ae5eaa797f95ffdeb066c39d", "b883911435cfe644ba43e3d2"]}
        if path in {"/api/v1/tts/document-jobs", "/api/v1/jobs/{job_id}/document/download"}:
            operation["description"] += (
                "\n\n新任务的 MP3 写入 ID3v2.3 专辑、艺术家、标题及曲序。专辑名由文档标题、音色名称及创建时间 UTC YYMMDDHHmm 组成；"
                "同名追加短序号。服务端保存只读 request.document.audio_metadata 快照（version=1、album、artist、album_artist），"
                "重试和幂等重放保留原值。分段按本任务选择顺序编号；完整音频不设置曲序。旧任务默认不补写。"
                "\n\n**English:** New document MP3s carry ID3v2.3 album, artist, album artist, title and track tags. "
                "Album names combine the document title, voice name and creation time in UTC YYMMDDHHmm, with a short suffix for collisions. "
                "The server saves a read-only request.document.audio_metadata snapshot (version=1, album, artist, album_artist); "
                "retries and idempotent replays retain it. Sections use selected-section order; complete audio has no track number. "
                "Existing jobs are not automatically retagged."
            )
        operation.setdefault("summary", zh + " / " + en.split(".", 1)[0])

    upload = schema["paths"]["/api/v1/tts/document-imports"]["post"]
    for parameter in upload.get("parameters", []):
        if parameter["name"] == "Idempotency-Key":
            parameter["required"] = True
            parameter["schema"] = {"type": "string", "minLength": 8, "maxLength": 128}
    upload["responses"]["200"] = {"description": "Identical import replay / 相同导入重放", "content": {
        "application/json": {"schema": {"$ref": "#/components/schemas/DocumentImportResponse"}}}}
