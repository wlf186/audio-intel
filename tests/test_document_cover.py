"""Covers are optional visual assets, never a chapter or guessed first figure."""
import io
import zipfile
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from audio_intel.document_cover import resolve_cover
from audio_intel.document_images import COVER_MANIFEST, ImageBundle, placements
from audio_intel.document_text import extract

LIMITS = (100_000, 2 * 1024**2)


def epub(root: Path, *, declaration="", page="", body="", href="jacket.png", corrupt=False) -> Path:
    path = root / "input/document-source.epub"
    path.parent.mkdir()
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("META-INF/container.xml",
                         '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                         '<rootfile full-path="OPS/content.opf"/></container>')
        properties = 'properties="cover-image"' if declaration == "v3" else ""
        metadata = '<meta name="cover" content="j"/>' if declaration == "v2" else ""
        guide = '<guide><reference type="cover" href="front.xhtml"/></guide>' if declaration == "guide" else ""
        front = '<itemref idref="f"/>' if page else ""
        archive.writestr("OPS/content.opf", f'''
            <package xmlns="http://www.idpf.org/2007/opf">
            <metadata>{metadata}</metadata>
            <manifest><item id="f" href="front.xhtml"/><item id="c" href="chapter.xhtml"/>
            <item id="j" href="{href}" {properties}/></manifest>
            <spine>{front}<itemref idref="c"/></spine>{guide}</package>''')
        archive.writestr("OPS/front.xhtml", page)
        archive.writestr("OPS/chapter.xhtml", "<p>Body text.</p>" + body)
        pixels = io.BytesIO()
        Image.new("RGB", (80, 120), "yellow").save(pixels, "PNG")
        archive.writestr("OPS/jacket.png", b"invalid" if corrupt else pixels.getvalue())
    return path


def snapshot(source: Path):
    path = source.parent / "document-images.zip"
    with ImageBundle(path, LIMITS[1]) as media:
        parsed = extract(source, *LIMITS, media=media)
        media.finish(parsed["text_hash"])
    images = []
    if path.exists():
        with zipfile.ZipFile(path) as archive:
            images = placements(archive, parsed["text_hash"], len(parsed["text"]))
    return parsed["text_hash"], path if path.exists() else None, images


@pytest.mark.parametrize("declaration", ["v2", "v3"])
def test_non_spine_jacket_survives_source_loss(tmp_path, declaration):
    source = epub(tmp_path, declaration=declaration)
    checksum, bundle, images = snapshot(source)
    assert not images and bundle.is_file()
    assert extract(source, *LIMITS)["text_hash"] == checksum
    historical = resolve_cover(tmp_path, checksum, LIMITS, None, [])
    source.unlink()
    current = resolve_cover(tmp_path, checksum, LIMITS, bundle, images)
    assert current and current == historical
    assert current.mime == "image/png" and current.placement is None
    assert resolve_cover(tmp_path, "changed", LIMITS, bundle, images) is None


@pytest.mark.parametrize("declaration", ["guide", "semantic"])
def test_cover_moves_once_and_chapter_reuse_survives(tmp_path, declaration):
    semantic = ' epub:type="cover"' if declaration == "semantic" else ""
    source = epub(tmp_path, declaration=declaration, page=f'<div{semantic}>Title <svg:image xlink:href="jacket.png"/></div>',
                  body='<img src="jacket.png"/>')
    checksum, bundle, images = snapshot(source)
    assert len(images) == 2 and images[0]["name"] == images[1]["name"]
    assert 0 < images[0]["offset"] < images[1]["offset"]
    current = resolve_cover(tmp_path, checksum, LIMITS, bundle, images)
    assert current and current.placement == 0
    legacy = tmp_path / "legacy.zip"
    with zipfile.ZipFile(bundle) as original, zipfile.ZipFile(legacy, "w") as dest:
        assert original.namelist().count(images[0]["name"]) == 1
        for name in original.namelist():
            if name != COVER_MANIFEST:
                dest.writestr(name, original.read(name))
    before = legacy.read_bytes()
    assert resolve_cover(tmp_path, checksum, LIMITS, legacy, images) == current
    assert legacy.read_bytes() == before
    source.unlink()
    assert resolve_cover(tmp_path, checksum, LIMITS, legacy, images) is None


@pytest.mark.parametrize("attrs", [
    {"page": '<img src="jacket.png"/>'},
    {"declaration": "v3", "href": "https://example.invalid/jacket.png"},
    {"declaration": "v2", "href": "../../jacket.png"},
    {"declaration": "v2", "corrupt": True},
])
def test_no_cover_for_unknown_illustrations_or_invalid_resources(tmp_path, attrs):
    source = epub(tmp_path, **attrs)
    checksum, bundle, images = snapshot(source)
    assert resolve_cover(tmp_path, checksum, LIMITS, bundle, images) is None


def test_corrupt_optional_jacket_is_ignored(tmp_path):
    source = epub(tmp_path, declaration="v3")
    checksum, bundle, images = snapshot(source)
    damaged = tmp_path / "broken.zip"
    with zipfile.ZipFile(bundle) as original, zipfile.ZipFile(damaged, "w") as dest:
        for name in original.namelist():
            dest.writestr(name, b"bad bytes" if name.endswith(".png") else original.read(name))
    assert resolve_cover(tmp_path, checksum, LIMITS, damaged, images) is None


def pdf(root: Path, title: str, width: int) -> Path:
    path = root / "input/document-source.pdf"
    path.parent.mkdir()
    writer = PdfWriter()
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    for index, text in enumerate((title, "This is the body.")):
        page = writer.add_blank_page(320, 480)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
        content = DecodedStreamObject()
        artwork = f"0.3 g 0 0 {width} 480 re f 1 g 40 40 40 60 re f" if not index else ""
        content.set_data(f"{artwork}\nBT /F1 12 Tf 20 415 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(content)
    writer.write(path)
    return path


@pytest.mark.parametrize(("title", "width", "detected"), [
    ("Book title", 320, True), ("Abstract of journal article", 320, False),
    ("Figure 1. Diagram", 320, False), ("Book title", 150, False), ("Just text", 0, False),
])
def test_only_cover_sheets_are_promoted(tmp_path, title, width, detected):
    source = pdf(tmp_path, title, width)
    checksum, bundle, images = snapshot(source)
    cover = resolve_cover(tmp_path, checksum, LIMITS, bundle, images)
    historical = resolve_cover(tmp_path, checksum, LIMITS, None, images)
    assert bool(cover) is detected
    assert historical == cover
    if detected:
        assert cover.placement == 0 and cover.mime == "image/jpeg"
        assert images[0]["offset"] > 0
        missing = resolve_cover(tmp_path, checksum, LIMITS, None, [])
        assert missing.data == cover.data and missing.placement is None
