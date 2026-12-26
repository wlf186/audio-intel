"""Bounded streaming exports. No complete audio or ZIP is stored on disk."""
from __future__ import annotations

import io
import threading
import zipfile
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

BLOCK = 256 * 1024
_lock = threading.Lock()
_leases: Counter[str] = Counter()
_deleting: set[str] = set()
_readers: Counter[str] = Counter()


def in_use(job_id: str) -> bool:
    with _lock:
        return bool(_leases[job_id] or _readers[job_id])


@contextmanager
def lease(job_id: str, limit: int) -> Iterator[None]:
    with _lock:
        if job_id in _deleting or sum(_leases.values()) >= limit:
            raise RuntimeError("Too many document downloads")
        _leases[job_id] += 1
    try:
        yield
    finally:
        with _lock:
            _leases[job_id] -= 1
            if not _leases[job_id]:
                del _leases[job_id]


@contextmanager
def reader_lease(job_id: str) -> Iterator[None]:
    """Protect waveform readers without consuming document download slots."""
    with _lock:
        if job_id in _deleting:
            raise FileNotFoundError("Task is being deleted")
        _readers[job_id] += 1
    try:
        yield
    finally:
        with _lock:
            _readers[job_id] -= 1
            if not _readers[job_id]:
                del _readers[job_id]


@contextmanager
def deletion_guard(job_id: str) -> Iterator[bool]:
    with _lock:
        allowed = not (_leases[job_id] or _readers[job_id]) and job_id not in _deleting
        if allowed:
            _deleting.add(job_id)
    try:
        yield allowed
    finally:
        if allowed:
            with _lock:
                _deleting.discard(job_id)


def validate_mp3(files: list[tuple[str, Path]]) -> None:
    import av
    expected = None
    if not files:
        raise ValueError("No document audio")
    for _, path in files:
        with av.open(str(path)) as source:
            if len(source.streams.audio) != 1:
                raise ValueError("Invalid document audio")
            audio = source.streams.audio[0]
            signature = (audio.codec_context.name, audio.codec_context.sample_rate, audio.codec_context.layout.name, audio.time_base)
            if signature[0] not in {"mp3", "mp3float"} or (expected is not None and expected != signature):
                raise ValueError("Document MP3 encoding parameters differ")
            expected = signature


class Sink(io.RawIOBase):
    def __init__(self) -> None:
        super().__init__()
        self.pending = bytearray()
        self.offset = 0

    def writable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return False

    def tell(self) -> int:
        return self.offset

    def write(self, value: Any) -> int:
        self.pending.extend(value)
        self.offset += len(value)
        return len(value)

    def drain(self) -> bytes:
        value = bytes(self.pending)
        self.pending.clear()
        return value


class _Mp3Sink(Sink):
    """Insert an optional picture into the first ID3v2.3 block, before any audio."""

    def __init__(self, cover_jpeg: bytes | None):
        super().__init__()
        self.cover_jpeg = cover_jpeg

    def drain(self) -> bytes:
        # FFmpeg's attached-picture muxer seeks back to write the tag size
        # after flushing the header. That leaves a zero size on a streaming
        # sink. Extend its completed text tag instead, once per download.
        if self.cover_jpeg:
            self._insert_cover(self.cover_jpeg)
            self.cover_jpeg = None
        return super().drain()

    def _insert_cover(self, jpeg: bytes) -> None:
        from PIL import Image
        from .document_images import MAX_SIDE

        if (len(jpeg) > 2 * 1024**2 or not jpeg.endswith(b"\xff\xd9")
                or len(self.pending) < 10 or not self.pending.startswith(b"ID3\x03\x00\x00")
                or any(value > 127 for value in self.pending[6:10])):
            return
        try:
            with Image.open(io.BytesIO(jpeg), formats=["JPEG"]) as image:
                if max(image.size) > MAX_SIDE:
                    return
                image.draft("RGB", (64, 64))
                image.load()
        except (OSError, ValueError, Image.DecompressionBombError):
            return

        # ISO-8859-1, JPEG, front cover (3), empty description. The tag size
        # uses seven bits per byte, while v2.3 frame lengths are big endian.
        fields = b"\x00image/jpeg\x00\x03\x00"
        payload_size = len(fields) + len(jpeg)
        shifts = (21, 14, 7, 0)
        old_size = sum(value << shift for value, shift in zip(self.pending[6:10], shifts))
        size = old_size + 10 + payload_size
        if size < 1 << 28:
            self.pending[6:10] = bytes((size >> shift) & 127 for shift in shifts)
            self.pending[10:10] = b"APIC" + payload_size.to_bytes(4, "big") + b"\x00\x00" + fields + jpeg


def zip_stream(files: list[tuple[str, Path]]) -> Iterator[bytes]:
    sink = Sink()
    with zipfile.ZipFile(sink, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
        for name, path in files:
            info = zipfile.ZipInfo(name)
            info.file_size = path.stat().st_size
            with path.open("rb") as source, archive.open(info, "w", force_zip64=True) as target:
                while chunk := source.read(BLOCK):
                    target.write(chunk)
                    yield sink.drain()
            if sink.pending:
                yield sink.drain()
    # Central-directory memory is bounded by the document's section count.
    if sink.pending:
        yield sink.drain()


def mp3_stream(files: list[tuple[str, Path]], metadata: dict[str, str] | None = None,
               *, cover_jpeg: bytes | None = None) -> Iterator[bytes]:
    import av
    sink = _Mp3Sink(cover_jpeg)
    cursor = 0
    expected = None
    with av.open(sink, "w", format="mp3", options={"write_xing": "0", "id3v2_version": "3", "write_id3v1": "0"}) as target:
        target.metadata.update(metadata or {})
        stream = None
        for _, path in files:
            with av.open(str(path)) as source:
                audio = source.streams.audio[0]
                signature = (audio.codec_context.name, audio.codec_context.sample_rate, audio.codec_context.layout.name, audio.time_base)
                if expected is None:
                    expected = signature
                    stream = target.add_stream_from_template(audio)
                elif signature != expected:
                    raise ValueError("Document MP3 encoding parameters differ")
                for packet in source.demux(audio):
                    if packet.dts is None:
                        continue
                    packet.pts = packet.dts = cursor
                    cursor += packet.duration
                    packet.stream = stream
                    target.mux(packet)
                    if len(sink.pending) >= BLOCK:
                        yield sink.drain()
    if sink.pending:
        yield sink.drain()


def compact_mp3(files: list[tuple[str, Path]], metadata: dict[str, str] | None = None,
                *, cover_jpeg: bytes | None = None) -> Iterator[bytes]:
    """Encode continuously across chapter boundaries, retaining only a small output buffer."""
    import av

    sink = _Mp3Sink(cover_jpeg)
    with av.open(sink, "w", format="mp3", options={"write_xing": "0", "id3v2_version": "3"}) as target:
        target.metadata.update(metadata or {})
        stream = target.add_stream("libmp3lame", rate=24000)
        stream.layout = "mono"
        stream.bit_rate = 32000
        for _, path in files:
            with av.open(str(path)) as source:
                for frame in source.decode(audio=0):
                    frame.pts = None
                    for packet in stream.encode(frame):
                        target.mux(packet)
                    if len(sink.pending) >= 16384:
                        yield sink.drain()
        for packet in stream.encode():
            target.mux(packet)
    if sink.pending:
        yield sink.drain()
