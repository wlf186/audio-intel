"""Render the offline reader with a synthetic short story and silent audio for screenshots."""

import base64
import hashlib
import json
import sys
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

import av
from PIL import Image

from audio_intel.audiobook import Book
from audio_intel.document_images import ImageBundle
from audio_intel.document_text import PDF_BOOK_VERSION


def render_book(root: Path, demo: dict) -> None:
    inputs = root / "input"
    inputs.mkdir()
    (root / "reading").mkdir()
    audio = root / "silence.mp3"
    with av.open(str(audio), "w") as container:
        stream = container.add_stream("libmp3lame", rate=24000)
        stream.layout = "mono"
        stream.bit_rate = 32000
        frame = av.AudioFrame(format="s16", layout="mono", samples=24000)
        frame.sample_rate = 24000
        frame.planes[0].update(bytes(frame.planes[0].buffer_size))
        for _ in range(24):
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    digest = hashlib.sha256(audio.read_bytes()).hexdigest()

    text = ""
    sections, sources, plans = [], [], {}
    for index, (title, lines) in enumerate(demo["chapters"]):
        identity = f"part{index}"
        start = len(text)
        text += "\n".join(lines) + "\n"
        sources.append(dict(id=identity, start=start, end=len(text)))
        sections.append(dict(id=identity, title=title, artifact_name=audio.name, duration=24, sample_rate=24000))
        plans[identity] = [dict(text=line) for line in lines]
        step = 24 * 24000 // len(lines)
        timing = [[n * step, (n + 1) * step] for n in range(len(lines))]
        (root / "reading" / f"{identity}.json").write_text(
            json.dumps(dict(version=1, sha256=digest, samples=timing)), encoding="utf-8"
        )
    text_hash = hashlib.sha256(text.encode()).hexdigest()
    (inputs / "document.txt").write_text(text, encoding="utf-8", newline="")
    manifest = dict(sections=sources, plans=plans, source_format="pdf", extraction_version=PDF_BOOK_VERSION)
    (inputs / "document.json").write_text(json.dumps(manifest), encoding="utf-8")
    illustration = BytesIO(base64.b64decode(demo["image"]))
    with ImageBundle(inputs / "document-images.zip", 2**20) as images, Image.open(illustration) as image:
        images.add(image, text.index("\n"), demo["alt"])
        images.finish(text_hash)
    job = dict(
        id="readme-book",
        request=dict(document=dict(title=demo["title"], text_hash=text_hash)),
        result=dict(artifacts=[dict(name=audio.name, sha256=digest)], document=dict(sections=sections)),
    )
    book = Book(job, root, [(audio.name, audio)])
    sys.stdout.buffer.writelines(book.html(book.sections, locale=demo["locale"]))


if __name__ == "__main__":
    with TemporaryDirectory(prefix="readme-book-") as directory:
        render_book(Path(directory), json.load(sys.stdin.buffer))
