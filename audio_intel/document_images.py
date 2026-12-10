"""Private, bounded image snapshots for document audiobook exports."""
from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_SIDE = 2400
MAX_PIXELS = 32_000_000
MAX_PLACEMENTS = 10_000
MANIFEST = "images.json"
FORMATS = {"JPEG", "PNG", "GIF", "WEBP"}


class ImageBundle:
    def __init__(self, path: Path, byte_limit: int):
        self.path = path
        self.byte_limit = byte_limit
        self.archive = None
        self.images = []
        self.assets = set()
        self.total_bytes = 0
        self.omitted = 0
        self.uncertain_pages: list[int] = []

    def __enter__(self):
        self.archive = zipfile.ZipFile(self.path, "w")
        return self

    def __exit__(self, *exc):
        self.archive.close()
        if exc[0] or not self.images:
            self.path.unlink(missing_ok=True)

    def raster(self, data: bytes, offset: int, alt: str) -> bool:
        try:
            with Image.open(io.BytesIO(data), formats=list(FORMATS)) as source:
                if source.width * source.height > MAX_PIXELS:
                    raise ValueError("Image exceeds pixel limit")
                return self.add(ImageOps.exif_transpose(source), offset, alt, photo=source.format == "JPEG")
        except (OSError, ValueError, Image.DecompressionBombError, UnidentifiedImageError):
            self.omitted += 1
            return False

    def add(self, image: Image.Image, offset: int, alt: str = "", *, photo: bool = False) -> bool:
        image.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
        mode = "RGB" if photo else "RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB"
        # Re-encode only pixels, so book downloads carry no original metadata or active content.
        pixels = Image.new(mode, image.size)
        pixels.paste(image.convert(mode))
        out = io.BytesIO()
        pixels.save(out, format="JPEG" if photo else "PNG", **({"quality": 90} if photo else {}))
        data = out.getvalue()
        if len(self.images) >= MAX_PLACEMENTS or self.total_bytes + len(data) > self.byte_limit:
            self.omitted += 1
            return False
        suffix = "jpg" if photo else "png"
        name = hashlib.sha256(data).hexdigest() + "." + suffix
        if name not in self.assets:
            self.archive.writestr(name, data)
            self.assets.add(name)
        self.total_bytes += len(data)
        self.images.append({"offset": offset, "name": name, "alt": alt[:500],
                            "width": pixels.width, "height": pixels.height})
        return True

    def finish(self, text_hash: str) -> None:
        if self.images:
            self.archive.writestr(MANIFEST, json.dumps({
                "version": 1, "text_hash": text_hash,
                "images": sorted(self.images, key=lambda image: image["offset"]),
            }, ensure_ascii=False))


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
