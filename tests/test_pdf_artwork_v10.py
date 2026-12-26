"""Exercise title-sheet drawings without retaining user uploads as fixtures."""
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pypdfium2
import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from audio_intel.document_images import ImageBundle
from audio_intel.document_pdf import page_text
from audio_intel.document_pdf_images import page_images


CURVE = '2 w 80 310 m 150 470 230 240 320 350 c S'
SCALES = '160 270 m 200 330 l 240 270 l h 90 350 m 310 310 l S 95 351 30 24 re S'
DOTS = ' '.join(f'{x} {y} m {x+9} {y+9} {x-9} {y+9} {x} {y} c f'
                for x in range(80, 321, 40) for y in range(290, 381, 30))


def title_sheet(drawing: str, *, heading_size: int = 26, fragment: bool = True,
                v10: bool = True, quote: str = 'Quotation below the drawing') -> tuple:
    writer = PdfWriter()
    writer.add_blank_page(400, 600)
    page = writer.add_blank_page(400, 600)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
                             NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({
        NameObject('/Font'): DictionaryObject({NameObject('/F1'): writer._add_object(font)})})
    stream = DecodedStreamObject()
    source = f'BT /F1 {heading_size} Tf 40 495 Td (Part Two) Tj ET\n{drawing}\n'
    if fragment:
        source += ' '.join(f'BT /F1 11 Tf {40+8*i} 210 Td ({ch}) Tj ET' for i, ch in enumerate(quote))
    else:
        source += f'BT /F1 11 Tf 40 210 Td ({quote}) Tj ET'
    stream.set_data(source.encode('ascii'))
    page[NameObject('/Contents')] = writer._add_object(stream)
    data = BytesIO()
    writer.write(data)
    text, rows = page_text(PdfReader(data).pages[1])
    if fragment:
        assert len(rows) > 22
    media = ImageBundle(Path('unused'), 1_000_000)
    with pypdfium2.PdfDocument(data.getvalue()) as pdf, ZipFile(BytesIO(), 'w') as archive:
        media.archive = archive
        actual = page_images(pdf, 1, media, 100, text, rows, legacy=False, v10=v10)
        assert actual == (text, rows)
        assert not media.omitted and media.cover is None
    return media, text


@pytest.mark.parametrize('drawing', [CURVE, SCALES, DOTS])
def test_drawing_between_heading_and_fragmented_quotation(drawing):
    media, source = title_sheet(drawing)
    image, = media.images
    assert image['offset'] == 100 + source.index('Q')
    assert image['width'] > 350 and 120 < image['height'] < 550
    assert image['name'].endswith('.png')
    assert not media.uncertain_pages
    assert not title_sheet(drawing, v10=False)[0].images


@pytest.mark.parametrize('decoration', [
    '0.8 g 40 175 315 90 re f 0 g 40 175 2 90 re f',
    '0.8 g 40 265 315 160 re f',
    ' '.join(f'40 {y} m 360 {y} l S' for y in range(270, 395, 20)),
])
def test_decorative_boxes_and_rules_are_not_drawings(decoration):
    media, _ = title_sheet(decoration)
    assert not media.images and not media.uncertain_pages


def test_unconfirmed_drawing_warns_unless_captioned():
    uncertain, _ = title_sheet(CURVE, heading_size=11)
    assert not uncertain.images and uncertain.uncertain_pages == [2]
    confirmed, _ = title_sheet(CURVE, heading_size=11, fragment=False, quote='Figure 2. Example')
    assert confirmed.images[0]['alt'] == 'Figure 2. Example'
    assert not confirmed.uncertain_pages
