"""On-demand artwork shared by whole-book estimates, HTML and MP3 downloads."""
from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import zipfile

from PIL import Image

from .document_images import MAX_SIDE, placements


def snapshot_images(root: Path, text_hash: str, text_length: int) -> tuple[Path | None, list[dict]]:
    for path in (root / "reading/document-images.zip", root / "input/document-images.zip"):
        try:
            if not path.resolve().is_relative_to(root.resolve()):
                continue
            with zipfile.ZipFile(path) as bundle:
                return path, placements(bundle, text_hash, text_length)
        except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile):
            continue
    return None, []


@dataclass(frozen=True)
class Artwork:
    data: bytes
    mime: str
    placement: int | None
    width: int
    height: int
    icon: bytes
    jpeg: bytes


def artwork(root: Path, text_hash: str, limits: tuple[int, int],
            image_path: Path | None, images: list[dict]) -> Artwork | None:
    from .document_cover import resolve_cover

    try:
        cover = resolve_cover(root, text_hash, limits, image_path, images)
        if not cover:
            return None
        with Image.open(BytesIO(cover.data), formats=["JPEG", "PNG"]) as source:
            width, height = source.size
            if max(width, height) > MAX_SIDE or cover.mime != Image.MIME[source.format]:
                return None
            source.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
            rgba = source.convert("RGBA")
            album = Image.new("RGB", rgba.size, "white")
            album.paste(rgba, mask=rgba.getchannel("A"))
            jpeg = BytesIO()
            album.save(jpeg, "JPEG", quality=88)
            rgba.thumbnail((64, 64), Image.Resampling.LANCZOS)
            square = Image.new("RGBA", (64, 64))
            square.paste(rgba, ((64 - rgba.width) // 2, (64 - rgba.height) // 2))
            icon = BytesIO()
            square.save(icon, "PNG")
            return Artwork(cover.data, cover.mime, cover.placement, width, height,
                           icon.getvalue(), jpeg.getvalue())
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile, Image.DecompressionBombError):
        # Optional artwork must not block a download of otherwise valid audio.
        return None


def album_cover(root: Path, text_hash: str, limits: tuple[int, int]) -> bytes | None:
    # MP3 downloads need neither the full manuscript nor the reading layout.
    path, images = snapshot_images(root, text_hash, limits[0])
    art = artwork(root, text_hash, limits, path, images)
    return art.jpeg if art else None
