"""An optional original jacket, independent of the chosen narration range."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import zipfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from threading import BoundedSemaphore
from typing import Any

from .document_images import COVER_MANIFEST, MAX_SIDE, encode_image, raster_image
from .document_text import HtmlText, _epub_package, _member, decode_text

MAX_BYTES = MAX_SIDE**2 * 5
_probe_slots = BoundedSemaphore(2)


@dataclass(frozen=True)
class Cover:
    data: bytes
    mime: str
    placement: int | None


@dataclass(frozen=True)
class EpubCover:
    asset: str
    page: str | None = None
    offset: int | None = None


def epub_cover(archive: zipfile.ZipFile, opf: str, package: Any, manifest: dict) -> EpubCover | None:
    """Prefer an identified jacket page over a potentially different catalog thumbnail."""
    def local(base: str, href: str | None) -> str | None:
        if href:
            try:
                name, _ = _member(base, href)
                if archive.getinfo(name).file_size:
                    return name
            except (ValueError, KeyError):
                pass
        return None

    meta = next((n.get("content") for n in package.iter()
                 if n.tag.endswith("}meta") and n.get("name") == "cover"), None)
    href = next((item.get("href") for item in manifest.values()
                 if "cover-image" in item.get("properties", "").split()), None)
    asset = local(opf, href) or local(opf, manifest.get(meta, {}).get("href"))
    guide = local(opf, next((n.get("href") for n in package.iter()
                             if n.tag.endswith("}reference") and n.get("type") == "cover"), None))
    first_id = next((n.get("idref") for n in package.iter() if n.tag.endswith("}itemref")), None)
    first = local(opf, manifest.get(first_id, {}).get("href"))
    for page in dict.fromkeys([guide, first]):
        if not page:
            continue
        if Path(page).suffix.lower() in {".png", ".jpeg", ".jpg", ".gif", ".webp"}:
            if page == guide:
                asset = asset or page
            continue
        # A chapter with an arbitrary first illustration is not a cover.
        if archive.getinfo(page).file_size > 1024**2:
            continue
        parser = HtmlText()
        try:
            parser.feed(decode_text(archive.read(page)))
        except (ValueError, TypeError, OSError, RuntimeError, zipfile.BadZipFile):
            continue
        if not parser.images:
            continue
        at, src, _ = parser.images[0]
        image = local(page, src)
        text = "".join(parser.parts)
        title_page = (page == guide or parser.cover_page or
                      Path(page).stem.lower() in {"cover", "coverpage", "cover-page"})
        if image and ((title_page and len(parser.images) == 1 and len(text.strip()) <= 360)
                      or (image == asset and not text[:at].strip())):
            return EpubCover(image, page, (at if text.strip() else 0) if page == first else None)
    return EpubCover(asset) if asset else None


def _probe(path: Path, archive_limit: int) -> None:
    """Child process. Read only the package, jacket assets or first physical PDF page."""
    if path.suffix == ".pdf":
        from .document_pdf_images import historical_cover
        data = historical_cover(path)
        offset = None
    else:
        with zipfile.ZipFile(path) as archive:
            cover = epub_cover(archive, *_epub_package(archive, archive_limit))
            if not cover:
                return
            image, photo = raster_image(archive.read(cover.asset))
            data = encode_image(image, photo)
            offset = cover.offset
    if data and len(data) <= min(MAX_BYTES, archive_limit):
        sys.stdout.buffer.write(json.dumps(offset).encode("ascii") + b"\n")
        sys.stdout.buffer.write(data)


@lru_cache(maxsize=2)
def _historical(path: Path, identity: tuple[int, int], archive_limit: int) -> tuple[int | None, bytes] | None:
    # Estimates and downloads often follow each other. Cache at most two
    # sanitized, dimension-bounded jackets, never a source book or export.
    command = [sys.executable, "-m", "audio_intel.document_cover", str(path), str(archive_limit)]
    with _probe_slots:
        result = subprocess.run(command, cwd=Path(__file__).resolve().parents[1],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=10)
    if not result.stdout:
        return None
    position, _, data = result.stdout.partition(b"\n")
    return json.loads(position), data


def resolve_cover(root: Path, text_hash: str, limits: tuple[int, int], image_path: Path | None,
                  images: list[dict]) -> Cover | None:
    """Resolve from the immutable job only. Never promote an arbitrary first image."""
    try:
        root = root.resolve()
        if image_path and image_path.resolve().is_relative_to(root):
            with zipfile.ZipFile(image_path) as archive:
                if COVER_MANIFEST in archive.namelist():
                    if archive.getinfo(COVER_MANIFEST).file_size > 1024:
                        return None
                    info = json.loads(archive.read(COVER_MANIFEST))
                    if info["version"] != 1 or info["text_hash"] != text_hash:
                        return None
                    name, index = info["name"], info["placement"]
                    if not name or not re.fullmatch(r"[0-9a-f]{64}\.(jpg|png)", name):
                        return None
                    if index is not None and (type(index) is not int or not 0 <= index < len(images)
                                              or images[index]["name"] != name):
                        return None
                    if not 0 < archive.getinfo(name).file_size <= MAX_BYTES:
                        return None
                    data = archive.read(name)
                    if hashlib.sha256(data).hexdigest() != name[:-4]:
                        return None
                    return Cover(data, "image/jpeg" if name.endswith(".jpg") else "image/png", index)

        for suffix in (".epub", ".pdf"):
            path = root / "input" / ("document-source" + suffix)
            if not path.is_file() or not path.resolve().is_relative_to(root):
                continue
            stat = path.stat()
            jacket = _historical(path, (stat.st_size, stat.st_mtime_ns), limits[1])
            if not jacket:
                return None
            offset, data = jacket
            photo = data.startswith(b"\xff\xd8")
            name = hashlib.sha256(data).hexdigest() + (".jpg" if photo else ".png")
            # EPUB supplies an exact source offset. Older PDF imports put the
            # full-page image either at zero or after the sparse title lines.
            # Never delete a later reuse of this image from the body.
            if suffix == ".pdf":
                index = 0 if images and images[0]["offset"] <= 900 and images[0]["name"] == name else None
            else:
                index = next((i for i, item in enumerate(images)
                              if item["name"] == name and item["offset"] == offset), None)
            return Cover(data, "image/jpeg" if photo else "image/png", index)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, zipfile.BadZipFile, subprocess.SubprocessError):
        return None
    return None


if __name__ == "__main__":
    _probe(Path(sys.argv[1]), int(sys.argv[2]))
