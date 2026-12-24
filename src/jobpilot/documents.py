"""Single-column documents with a local text and reading-order check."""

import io
import re
from html import escape
from pathlib import Path
from threading import Lock

from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph

from .i18n import tr

LOCK = Lock()
STYLES = {
    "name": (22, 26, True, "#142c40", 0),
    "title": (13, 17, True, "#00665f", 4),
    "contact": (9.4, 13, False, "#31465a", 6),
    "section": (10, 14, True, "#00665f", 13),
    "role": (10.5, 14, True, "#142c40", 8),
    "date": (9, 12, False, "#42566a", 1),
    "body": (10, 13.6, False, "#162f42", 4),
    "bullet": (10, 13.5, False, "#162f42", 4),
    "letter": (11, 17, False, "#162f42", 14),
}


def fonts():
    if "Pilot" in pdfmetrics.getRegisteredFontNames():
        return
    for folder, name in [
        ("/System/Library/Fonts/Supplemental", "Arial"),
        ("/usr/share/fonts/truetype/dejavu", "DejaVuSans"),
    ]:
        path = Path(folder)
        if (path / (name + ".ttf")).exists():
            bold = name + (" Bold" if name == "Arial" else "-Bold")
            pdfmetrics.registerFont(TTFont("Pilot", str(path / (name + ".ttf"))))
            pdfmetrics.registerFont(TTFont("PilotBold", str(path / (bold + ".ttf"))))
            return
    raise ValueError(tr("documents.arial_or_dejavu_sans_required"))


def layout(page, scale):
    width = A4[0] - 88
    y = A4[1] - 39
    blocks = []
    for kind, text in page:
        size, leading, bold, color, space = STYLES[kind]
        style = ParagraphStyle(
            kind,
            fontName="PilotBold" if bold else "Pilot",
            fontSize=size * scale,
            leading=leading * scale,
            textColor=colors.HexColor(color),
            leftIndent=11 if kind == "bullet" else 0,
            firstLineIndent=-11 if kind == "bullet" else 0,
        )
        para = Paragraph(escape(text), style)
        _, height = para.wrap(width, A4[1])
        y -= space * scale + height
        blocks.append((para, y, kind))
    return blocks


def normalize(s):
    return re.sub(r"\s+", "", s)


def verify(raw, pages):
    pdf = PdfReader(io.BytesIO(raw))
    if len(pdf.pages) != len(pages):
        raise ValueError(tr("documents.pdf_page_count_changed"))
    for page, lines in zip(pdf.pages, pages, strict=True):
        if normalize(page.extract_text()) != normalize("".join(text for _, text in lines)):
            raise ValueError(tr("documents.pdf_text_verification_failed"))


def render(pages):
    with LOCK:
        fonts()
        out = io.BytesIO()
        pdf = Canvas(out, pagesize=A4, invariant=True)
        pdf.setTitle(pages[0][0][1])
        pdf.setAuthor(pages[0][0][1])
        for page in pages:
            for scale in (1, 0.97, 0.94, 0.91, 0.88):
                blocks = layout(page, scale)
                if blocks[-1][1] >= 34:
                    break
            else:
                raise ValueError(tr("documents.too_much_text_for_this_page_shorten"))
            for para, y, kind in blocks:
                para.drawOn(pdf, 44, y)
                if kind == "section":
                    pdf.setStrokeColor(colors.HexColor("#b0d4cf"))
                    pdf.line(44, y - 1, A4[0] - 44, y - 1)
            pdf.showPage()
        pdf.save()
        raw = out.getvalue()
    verify(raw, pages)
    return raw
