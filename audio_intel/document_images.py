"""Private, bounded image snapshots for document audiobook exports."""
from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from pathlib import Path

from PIL import Image, ImageOps

MAX_SIDE = 2400
MAX_PIXELS = 32_000_000
MAX_PLACEMENTS = 10_000
MANIFEST = "images.json"
COVER_MANIFEST = "cover.json"
FORMATS = {"JPEG", "PNG", "GIF", "WEBP"}


def encode_image(image: Image.Image, photo: bool) -> bytes:
    """Re-encode only pixels, without original metadata or active content."""
    image.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    mode = "RGB" if photo else "RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB"
    pixels = Image.new(mode, image.size)
    pixels.paste(image.convert(mode))
    out = io.BytesIO()
    pixels.save(out, format="JPEG" if photo else "PNG", **({"quality": 90} if photo else {}))
    return out.getvalue()


def raster_image(data: bytes) -> tuple[Image.Image, bool]:
    with Image.open(io.BytesIO(data), formats=list(FORMATS)) as source:
        if source.width * source.height > MAX_PIXELS:
            raise ValueError("Image exceeds pixel limit")
        return ImageOps.exif_transpose(source), source.format == "JPEG"


class ImageBundle:
    def __init__(self, path: Path, byte_limit: int):
        self.path = path
        self.byte_limit = byte_limit
        self.archive = None
        self.images = []
        self.cover: dict | None = None
        self.assets = set()
        self.total_bytes = 0
        self.omitted = 0
        self.uncertain_pages: list[int] = []

    def __enter__(self):
        self.archive = zipfile.ZipFile(self.path, "w")
        return self

    def __exit__(self, *exc):
        self.archive.close()
        if exc[0] or not (self.images or self.cover):
            self.path.unlink(missing_ok=True)

    def raster(self, data: bytes, offset: int | None, alt: str) -> bool:
        try:
            image, photo = raster_image(data)
            return self.add(image, offset, alt, photo=photo)
        except (OSError, ValueError, Image.DecompressionBombError):
            self.omitted += 1
            return False

    def add(self, image: Image.Image, offset: int | None, alt: str = "", *, photo: bool = False) -> bool:
        data = encode_image(image, photo)
        if len(self.images) >= MAX_PLACEMENTS or self.total_bytes + len(data) > self.byte_limit:
            self.omitted += 1
            return False
        suffix = "jpg" if photo else "png"
        name = hashlib.sha256(data).hexdigest() + "." + suffix
        if name not in self.assets:
            self.archive.writestr(name, data)
            self.assets.add(name)
        self.total_bytes += len(data)
        if offset is None:
            # An EPUB jacket declared outside the spine has no chapter position.
            self.cover = {"name": name}
        else:
            self.images.append({"offset": offset, "name": name, "alt": alt[:500],
                                "width": image.width, "height": image.height})
        return True

    def finish(self, text_hash: str) -> None:
        if self.images or self.cover:
            images = sorted(self.images, key=lambda image: image["offset"])
            self.archive.writestr(MANIFEST, json.dumps({
                "version": 1, "text_hash": text_hash, "images": images,
            }, ensure_ascii=False))
            # Keep the chapter manifest unchanged, including the original placement
            # for chapter ZIPs. An explicit null records a checked, absent cover.
            self.archive.writestr(COVER_MANIFEST, json.dumps({
                "version": 1, "text_hash": text_hash,
                "name": self.cover["name"] if self.cover else None,
                "placement": next((i for i, image in enumerate(images) if image is self.cover), None),
            }))


def placements(archive: zipfile.ZipFile, text_hash: str, length: int) -> list[dict]:
    if archive.getinfo(MANIFEST).file_size > 32 * 1024**2:
        raise ValueError("Oversized image manifest")
    info = json.loads(archive.read(MANIFEST))
    if info["version"] != 1 or info["text_hash"] != text_hash or len(info["images"]) > MAX_PLACEMENTS:
        raise ValueError("Image snapshot mismatch")
    images = info["images"]
    for image in images:
        if not (type(image["offset"]) is int and 0 <= image["offset"] <= length
                and re.fullmatch(r"[0-9a-f]{64}\.(png|jpg)", image["name"])
                and isinstance(image["alt"], str) and len(image["alt"]) <= 500
                and all(type(image[k]) is int and 0 < image[k] <= MAX_SIDE for k in ("width", "height"))
                and 0 < archive.getinfo(image["name"]).file_size <= MAX_SIDE**2 * 5):
            raise ValueError("Invalid image placement")
        ranges = image.get("text_ranges", [])
        if (not isinstance(ranges, list) or len(ranges) > 5000 or
                any(not isinstance(pair, list) or len(pair) != 2 or
                    any(type(at) is not int for at in pair) or not 0 <= pair[0] < pair[1] <= length
                    for pair in ranges)):
            raise ValueError("Invalid image text ranges")
    return images


def bundle_digest(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()
