"""Scoped form limits; all other endpoints keep their existing parsing policy."""
from __future__ import annotations

from typing import Any
from fastapi import HTTPException, Request
from fastapi.routing import APIRoute


def document_route_class(config: Any) -> type[APIRoute]:
    class DocumentRoute(APIRoute):
        def get_route_handler(self):
            handler = super().get_route_handler()
            audio = self.path in {"/api/v1/asr/jobs", "/v1/audio/transcriptions"}
            export = "POST" in self.methods and self.path in {
                "/api/v1/jobs/{job_id}/document/download", "/api/v1/jobs/{job_id}/document/estimate",
            }
            if self.path != "/api/v1/tts/document-jobs" and not audio and not export:
                return handler

            async def route(request: Request):
                from .api import _admission_authenticated, require_api_key, SESSION_COOKIE
                if not _admission_authenticated(request):
                    # Authentication must precede the explicit form parser too.
                    from fastapi.security import HTTPAuthorizationCredentials
                    scheme, _, token = request.headers.get("authorization", "").partition(" ")
                    require_api_key(request, HTTPAuthorizationCredentials(scheme=scheme, credentials=token) if token else None,
                                    request.cookies.get(SESSION_COOKIE))
                if audio:
                    from .audio_upload import AudioParser
                    parser = AudioParser(request, config)
                    try:
                        request._form = await parser.parse()
                        return await handler(request)
                    finally:
                        # Also clean up when the request cancellation scope is cancelled.
                        parser.cleanup()
                receive = request._receive
                total = 0
                limit = 1024**2
                if export:
                    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/x-www-form-urlencoded":
                        raise HTTPException(422, "Use application/x-www-form-urlencoded for export selections")
                else:
                    limit += min(config.max_upload_bytes, 100 * 1024**2)

                async def bounded_receive():
                    nonlocal total
                    message = await receive()
                    total += len(message.get("body", b""))
                    if total > limit:
                        raise HTTPException(413, "Document form exceeds the limit")
                    return message

                request._receive = bounded_receive
                async with request.form(max_files=0 if export else 1, max_fields=config.max_document_sections + 32) as form:
                    if export:
                        if len(form.getlist("include_read_only")) > 1:
                            raise HTTPException(422, "Provide include_read_only only once")
                        if {"section_id", "section_ids", "include_read_only"}.intersection(request.query_params):
                            raise HTTPException(422, "Send section_ids and include_read_only only in the form")
                    if sum(len(str(value).encode("utf-8")) for _, value in form.multi_items() if isinstance(value, str)) > 1024**2:
                        raise HTTPException(413, "Document form fields exceed the limit")
                    return await handler(request)
            return route
    return DocumentRoute
