"""Streaming album artwork must leave the audio and text tags intact."""
from __future__ import annotations

import io
from contextlib import closing

import av
import pytest
from PIL import Image

from audio_intel.document_download import compact_mp3, mp3_stream


@pytest.fixture
def chapter(tmp_path):
    path = tmp_path / "part.mp3"
    with av.open(str(path), "w", format="mp3",
                 options={"write_xing": "0", "id3v2_version": "0", "write_id3v1": "0"}) as container:
        stream = container.add_stream("libmp3lame", rate=24000)
        stream.layout = "mono"
        stream.bit_rate = 96000
        frame = av.AudioFrame(format="fltp", layout="mono", samples=24000)
        frame.sample_rate = 24000
        frame.planes[0].update(bytes(frame.planes[0].buffer_size))
        for packet in stream.encode(frame):
            container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    assert not path.read_bytes().startswith(b"ID3")
    return path.name, path


@pytest.fixture
def picture():
    buffer = io.BytesIO()
    Image.new("RGB", (160, 240), "teal").save(buffer, format="JPEG")
    return buffer.getvalue()


@pytest.mark.parametrize("encoder", [mp3_stream, compact_mp3])
def test_stream_front_cover_keeps_tags_and_audio(encoder, chapter, picture):
    before = chapter[1].read_bytes()
    album = {"album": "书名 · Vivian", "artist": "Vivian", "album_artist": "Vivian",
             "title": "书名 · 完整音频"}
    files = [chapter] * 26
    plain = b"".join(encoder(files, album))
    chunks = list(encoder(files, album, cover_jpeg=picture))
    assert len(chunks) > 1
    data = b"".join(chunks)
    assert data.startswith(b"ID3\x03\x00\x00")
    assert data.count(b"APIC") == 1
    assert len(data) - len(plain) == 24 + len(picture)
    assert int.from_bytes(data[14:18], "big") == len(picture) + 14
    assert data[20:34] == b"\x00image/jpeg\x00\x03\x00"
    assert data[34:34+len(picture)] == picture
    assert data[34+len(picture):] == plain[10:]
    assert chapter[1].read_bytes() == before
    with av.open(io.BytesIO(data)) as source:
        assert album.items() <= source.metadata.items()
        assert len(source.streams.video) == 1
        cover = source.streams.video[0]
        assert cover.disposition & av.stream.Disposition.attached_pic
        assert cover.metadata["comment"] == "Cover (front)"
        assert (cover.width, cover.height) == (160, 240)
        assert sum(frame.samples for frame in source.decode(audio=0)) >= len(files) * 24000
    if encoder is mp3_stream:
        with av.open(io.BytesIO(data)) as source:
            assert b"".join(bytes(packet) for packet in source.demux(audio=0)) == before * len(files)


@pytest.mark.parametrize("encoder", [mp3_stream, compact_mp3])
def test_historical_audio_and_bad_art(encoder, chapter, picture):
    # Older document requests lack a server-owned album snapshot.
    plain = b"".join(encoder([chapter]))
    assert b"APIC" not in plain
    for invalid in (b"not a JPEG\xff\xd9", picture[:-10], picture[:90] + b"\xff\xd9"):
        assert b"".join(encoder([chapter], cover_jpeg=invalid)) == plain
    with av.open(io.BytesIO(b"".join(encoder([chapter], cover_jpeg=picture)))) as source:
        assert "album" not in source.metadata
        assert source.streams.video[0].disposition & av.stream.Disposition.attached_pic
        assert next(source.decode(audio=0)).samples > 0


@pytest.mark.parametrize("encoder", [mp3_stream, compact_mp3])
def test_first_block_has_complete_art_before_last_chapter_is_opened(encoder, chapter, tmp_path):
    image = io.BytesIO()
    Image.new("RGB", (1024, 1024), "teal").save(image, format="JPEG")
    jpeg = image.getvalue()
    assert len(jpeg) > 16384
    files = [chapter] * 26 + [("missing.mp3", tmp_path / "missing.mp3")]
    with closing(encoder(files, cover_jpeg=jpeg)) as stream:
        first = next(stream)
    assert jpeg in first
    with av.open(io.BytesIO(first)) as source:
        assert source.streams.video[0].width == 1024
        assert next(source.decode(audio=0)).samples > 0
