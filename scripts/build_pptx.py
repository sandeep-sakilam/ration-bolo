"""Build docs/Ration-Bolo-Deck.pptx from the jury deck (docs/deck.html).

Same content and the same computed numbers as the PDF: the HTML is filled by
scripts/build_deck.py (stats from the code, measured values from app/numbers.json) and every
slide becomes real, editable PowerPoint text, 16:9, one font family (Calibri).

Sizes (organisers' finale rules): slide titles 32–36 pt, body 18–22 pt, key numbers 40–48 pt,
tables 16–18 pt, footnotes and sources 12–14 pt. At most 6 bullets and about 40 body words a
slide. The build fails if any shape leaves the slide, any text box or table cell overflows
(text is measured with Carlito, metric-compatible with Calibri), any non-footnote text is
under 16 pt, or a slide has too many bullets or words.

Usage: python scripts/build_pptx.py [--video URL] [--live URL]
"""

from __future__ import annotations

import argparse
import importlib.util
import math
import re
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import lxml.html
from PIL import ImageFont
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "docs" / "Ration-Bolo-Deck.pptx"
FONT = "Calibri"
FONT_FILES = {  # Carlito has Calibri's metrics; DejaVu (wider) is a conservative fallback
    False: ("/usr/share/fonts/truetype/crosextra/Carlito-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    True: ("/usr/share/fonts/truetype/crosextra/Carlito-Bold.ttf",
           "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
}  # fmt: skip
MAX_SLIDES = 14
MAX_BULLETS = 6
MAX_WORDS = 50  # body words a slide (target about 40); titles and footnotes not counted

W, H = Inches(13.333), Inches(7.5)
LEFT, RIGHT, TOP, BOTTOM = Inches(0.8), Inches(0.8), Inches(0.6), Inches(0.7)
CONTENT_W = W - LEFT - RIGHT
LINE = 1.2  # exact line spacing, as a multiple of the font size
# Boxes are sized as if lines were 1.45x the font size and 5% narrower, so a viewer that
# ignores exact spacing or wraps a word earlier (PowerPoint for the web, Keynote, Google
# Slides) still keeps the text inside its box.
LAYOUT_LINE = 1.45
LAYOUT_WIDTH = 0.95
BULLET_INDENT = Inches(0.32)
BOX_PAD_X, BOX_PAD_Y = Inches(0.22), Inches(0.15)
CELL_PAD_X, CELL_PAD_Y = Inches(0.1), Inches(0.05)
GAP = Inches(0.15)

GREEN, BROWN, INK, GREY = "0D6B4F", "8A4A0F", "1D2320", "4F5852"
PAPER, WHITE, BORDER, ORANGE = "FBF9F4", "FFFFFF", "C9C1B1", "E07A1F"

# Allowed sizes (pt) by role; footnotes are the only text under 16 pt.
SIZES = {"title": (32, 36), "body": (18, 22), "stat": (40, 48), "table": (16, 18),
         "footnote": (12, 14)}  # fmt: skip
ROLE_SIZE = {"title": 36, "body": 20, "lead": 22, "label": 18, "stat": 44, "table": 18,
             "footnote": 14, "footer": 12}  # fmt: skip


def _load_build_deck() -> Any:
    spec = importlib.util.spec_from_file_location("build_deck", ROOT / "scripts" / "build_deck.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- text measurement -------------------------------------------------------------------


@lru_cache(maxsize=64)
def _font(size: float, bold: bool) -> ImageFont.FreeTypeFont:
    for path in FONT_FILES[bold]:
        if Path(path).exists():
            return ImageFont.truetype(path, size=max(1, round(size * 10)))
    raise SystemExit("no font found to measure text (install fonts-crosextra-carlito)")


def carlito_available() -> bool:
    return Path(FONT_FILES[False][0]).exists() and Path(FONT_FILES[True][0]).exists()


def text_width(text: str, size: float, bold: bool) -> float:
    """Width in points (fonts are loaded at 10× for precision)."""
    return float(_font(size, bold).getlength(text)) / 10


@dataclass
class Run:
    text: str
    bold: bool = False
    color: str = INK


@dataclass
class Para:
    runs: list[Run]
    size: float
    bullet: str | None = None  # "•", "1." … or None
    space_after: float = 6.0
    color: str = INK
    bold: bool = False


def wrapped_lines(runs: list[tuple[str, float, bool]], width_pt: float) -> int:
    """Greedy word wrap of (text, size, bold) runs into ``width_pt``; returns the line count."""
    words: list[tuple[str, float, bool]] = []
    for text, size, bold in runs:
        for i, part in enumerate(re.split(r"( )", text)):
            if part == " ":
                words.append((" ", size, bold))
            elif part:
                if words and words[-1][0] != " " and i == 0:
                    words[-1] = (words[-1][0] + part, size, bold or words[-1][2])
                else:
                    words.append((part, size, bold))
    lines, x = 1, 0.0
    pending_space = 0.0
    for word, size, bold in words:
        if word == " ":
            pending_space = text_width(" ", size, bold)
            continue
        w = text_width(word, size, bold)
        if x and x + pending_space + w > width_pt:
            lines, x = lines + 1, w
        else:
            x += (pending_space if x else 0) + w
        pending_space = 0.0
    return lines


def para_height(p: Para, width: int) -> float:
    """Height in points of one paragraph set in a frame ``width`` EMU wide."""
    inner = (width - (BULLET_INDENT if p.bullet else 0)) / 12700 * LAYOUT_WIDTH
    runs = [(r.text, p.size, r.bold or p.bold) for r in p.runs]
    return wrapped_lines(runs, inner) * p.size * LAYOUT_LINE + p.space_after


def paras_height(paras: list[Para], width: int) -> int:
    pts = sum(para_height(p, width) for p in paras)
    if paras:
        pts -= paras[-1].space_after
    return Emu(math.ceil(pts * 12700))


# --- HTML to paragraphs ----------------------------------------------------------------


def _classes(el: Any) -> set[str]:
    return set((el.get("class") or "").split())


def runs_of(el: Any, bold: bool = False, color: str = INK) -> list[Run]:
    out: list[Run] = []
    if el.text:
        out.append(Run(el.text, bold, color))
    for child in el:
        b, c = bold, color
        if child.tag in ("b", "strong"):
            b = True
        if "verify" in _classes(child):
            b, c = True, BROWN
        out.extend(runs_of(child, b, c))
        if child.tail:
            out.append(Run(child.tail, bold, color))
    # collapse whitespace across runs
    clean: list[Run] = []
    for r in out:
        text = re.sub(r"\s+", " ", r.text)
        if text:
            clean.append(Run(text, r.bold, r.color))
    if clean:
        clean[0].text = clean[0].text.lstrip()
        clean[-1].text = clean[-1].text.rstrip()
    return [r for r in clean if r.text]


def paras_of(el: Any) -> list[Para]:
    """Paragraphs for a text element (h1, h2, h3, p, ul, ol)."""
    cls = _classes(el)
    if el.tag in ("ul", "ol"):
        items = el.findall("li")
        return [
            Para(runs_of(li), ROLE_SIZE["body"], "•" if el.tag == "ul" else f"{i}.", 8)
            for i, li in enumerate(items, 1)
        ]
    if el.tag in ("h1", "h2"):
        return [Para(runs_of(el, True, GREEN), ROLE_SIZE["title"], None, 0, GREEN, True)]
    if el.tag == "h3":
        return [Para(runs_of(el, True, GREEN), ROLE_SIZE["body"], None, 6, GREEN, True)]
    if "big" in cls:
        return [Para(runs_of(el, True, GREEN), ROLE_SIZE["stat"], None, 4, GREEN, True)]
    if "note" in cls:
        return [Para(runs_of(el, False, GREY), ROLE_SIZE["footnote"], None, 0, GREY)]
    if "section" in cls:
        return [Para(runs_of(el, True, BROWN), ROLE_SIZE["label"], None, 0, BROWN, True)]
    if "lead" in cls:
        return [Para(runs_of(el), ROLE_SIZE["lead"], None, 8)]
    return [Para(runs_of(el), ROLE_SIZE["body"], None, 8)]


# --- drawing -----------------------------------------------------------------------------


def _rgb(hex_: str) -> RGBColor:
    return RGBColor.from_string(hex_)


def _set_bullet(paragraph: Any, bullet: str | None) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    for tag in ("a:buNone", "a:buChar", "a:buAutoNum", "a:buFont"):
        for old in p_pr.findall(qn(tag)):
            p_pr.remove(old)
    if bullet is None:
        p_pr.set("marL", "0")
        p_pr.set("indent", "0")
        p_pr.append(p_pr.makeelement(qn("a:buNone"), {}))
        return
    p_pr.set("marL", str(int(BULLET_INDENT)))
    p_pr.set("indent", str(-int(Inches(0.26))))
    font = p_pr.makeelement(qn("a:buFont"), {"typeface": FONT})
    p_pr.append(font)
    if bullet == "•":
        p_pr.append(p_pr.makeelement(qn("a:buChar"), {"char": "•"}))
    else:
        p_pr.append(p_pr.makeelement(qn("a:buAutoNum"), {"type": "arabicPeriod"}))


def fill_frame(frame: Any, paras: list[Para]) -> None:
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.NONE
    for i, p in enumerate(paras):
        paragraph = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
        paragraph.line_spacing = Pt(round(p.size * LINE))
        paragraph.space_after = Pt(p.space_after if i < len(paras) - 1 else 0)
        paragraph.space_before = Pt(0)
        _set_bullet(paragraph, p.bullet)
        for r in p.runs:
            run = paragraph.add_run()
            run.text = r.text
            run.font.name = FONT
            run.font.size = Pt(p.size)
            run.font.bold = r.bold or p.bold
            run.font.color.rgb = _rgb(r.color if r.color != INK else p.color)


def add_text(slide: Any, paras: list[Para], x: int, y: int, w: int, name: str = "Text") -> int:
    h = paras_height(paras, w)
    box = slide.shapes.add_textbox(x, y, w, h)
    box.name = name
    frame = box.text_frame
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    frame.vertical_anchor = MSO_ANCHOR.TOP
    fill_frame(frame, paras)
    return int(h)


def add_rect(slide: Any, x: int, y: int, w: int, h: int, fill: str, line: str | None,
             rounded: bool = True, name: str = "Box") -> Any:  # fmt: skip
    shape = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE, x, y, w, h
    )
    shape.name = name
    if rounded:
        shape.adjustments[0] = 0.06
    shape.fill.solid()
    shape.fill.fore_color.rgb = _rgb(fill)
    if line:
        shape.line.color.rgb = _rgb(line)
        shape.line.width = Pt(1)
    else:
        shape.line.fill.background()
    shape.shadow.inherit = False
    return shape


@dataclass
class Layout:
    slide: Any
    dry: bool = False
    drawn: list[Any] = field(default_factory=list)


def block(lay: Layout, el: Any, x: int, y: int, w: int) -> int:
    """Draw (or, when ``lay.dry``, only measure) one block; returns its height in EMU."""
    cls = _classes(el)
    if el.tag == "table":
        return table(lay, el, x, y, w)
    if el.tag == "div" and cls & {"cols", "cols3", "grid2", "kpis"}:
        return grid(lay, el, x, y, w, cls)
    if el.tag == "div":  # a box, or a plain column wrapper
        boxed = "box" in cls or "kpi" in cls
        pad_x, pad_y = (BOX_PAD_X, BOX_PAD_Y) if boxed else (0, 0)
        inner_w = w - 2 * pad_x
        children = [c for c in el if isinstance(c.tag, str)]
        heights = [block(Layout(lay.slide, True), c, 0, 0, inner_w) for c in children]
        inner_h = sum(heights) + GAP * max(0, len(children) - 1)
        h = inner_h + 2 * pad_y
        if "quote" in cls:
            h = max(h, Inches(1.4))
        if not lay.dry:
            if boxed:
                add_rect(lay.slide, x, y, w, h, WHITE, BORDER)
            if "quote" in cls:
                add_rect(lay.slide, x, y + Inches(0.06), Inches(0.07), h - Inches(0.12),
                         ORANGE, None, rounded=False, name="Accent")  # fmt: skip
            cy = y + pad_y
            for c, ch in zip(children, heights, strict=True):
                block(lay, c, x + pad_x, cy, inner_w)
                cy += ch + GAP
        return int(h)
    paras = paras_of(el)
    if lay.dry:
        return int(paras_height(paras, w))
    name = (
        "Footnote" if "note" in cls
        else "Title" if el.tag in ("h1", "h2")
        else "Label" if "section" in cls
        else "Text"
    )  # fmt: skip
    return add_text(lay.slide, paras, x, y, w, name)


def grid(lay: Layout, el: Any, x: int, y: int, w: int, cls: set[str]) -> int:
    n = 3 if "cols3" in cls else 4 if "kpis" in cls else 2
    gap = (
        Inches(0.4) if "cols" in cls else Inches(0.3) if cls & {"cols3", "grid2"} else Inches(0.25)
    )
    col_w = int((w - gap * (n - 1)) / n)
    children = [c for c in el if isinstance(c.tag, str)]
    rows = [children[i : i + n] for i in range(0, len(children), n)]
    total = 0
    row_gap = Inches(0.3)
    for r, row in enumerate(rows):
        hs = [block(Layout(lay.slide, True), c, 0, 0, col_w) for c in row]
        row_h = max(hs)
        if not lay.dry:
            for i, c in enumerate(row):
                # boxes in one row share the row height
                if _classes(c) & {"box", "kpi"}:
                    c.set("data-h", str(row_h))
                block_in_row(lay, c, x + i * (col_w + gap), y + total, col_w, row_h)
        total += row_h + (row_gap if r < len(rows) - 1 else 0)
    return int(total)


def block_in_row(lay: Layout, el: Any, x: int, y: int, w: int, row_h: int) -> None:
    """Draw a grid cell; boxes stretch to the row height so a row lines up."""
    cls = _classes(el)
    if not cls & {"box", "kpi"}:
        block(lay, el, x, y, w)
        return
    add_rect(lay.slide, x, y, w, row_h, WHITE, BORDER)
    if "quote" in cls:
        add_rect(lay.slide, x, y + Inches(0.06), Inches(0.07), row_h - Inches(0.12), ORANGE,
                 None, rounded=False, name="Accent")  # fmt: skip
    inner_w = w - 2 * BOX_PAD_X
    cy = y + BOX_PAD_Y
    for c in [c for c in el if isinstance(c.tag, str)]:
        cy += block(lay, c, x + BOX_PAD_X, cy, inner_w) + GAP


def _cell_paras(cell: Any, header: bool) -> list[Para]:
    color = GREEN if header else INK
    return [Para(runs_of(cell, header, color), ROLE_SIZE["table"], None, 0, color, header)]


def table(lay: Layout, el: Any, x: int, y: int, w: int) -> int:
    rows = el.findall(".//tr")
    cells = [[c for c in tr if c.tag in ("td", "th")] for tr in rows]
    first = max(
        text_width(" ".join(r.text for r in runs_of(row[0])), ROLE_SIZE["table"], True)
        for row in cells
    )
    col1 = min(int(w * 0.42), Emu(int((first + 2 * CELL_PAD_X / 12700 + 8) * 12700)))
    widths = [col1, w - col1]
    heights = []
    for r, row in enumerate(cells):
        hs = [
            paras_height(_cell_paras(c, r == 0), widths[i] - 2 * CELL_PAD_X) + 2 * CELL_PAD_Y
            for i, c in enumerate(row)
        ]
        heights.append(max(hs))
    total = sum(heights)
    if lay.dry:
        return int(total)
    shape = lay.slide.shapes.add_table(len(cells), 2, x, y, w, total)
    shape.name = "Table"
    tbl = shape.table
    tbl.first_row = True
    tbl.horz_banding = False
    for i, cw in enumerate(widths):
        tbl.columns[i].width = cw
    for r, row in enumerate(cells):
        tbl.rows[r].height = heights[r]
        for i, c in enumerate(row):
            cell = tbl.cell(r, i)
            cell.margin_left = cell.margin_right = CELL_PAD_X
            cell.margin_top = cell.margin_bottom = CELL_PAD_Y
            cell.vertical_anchor = MSO_ANCHOR.TOP
            cell.fill.solid()
            cell.fill.fore_color.rgb = _rgb(WHITE if r else "E7F1EC")
            fill_frame(cell.text_frame, _cell_paras(c, r == 0))
    # The table style's own fonts and borders are replaced by the cells above.
    return int(total)


def draw_slide(prs: Any, section: Any, number: int) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])  # blank
    bg = slide.background.fill
    bg.solid()
    bg.fore_color.rgb = _rgb(PAPER)
    add_rect(slide, 0, 0, Inches(0.18), H, GREEN, None, rounded=False, name="Bar")
    lay = Layout(slide)
    y = TOP
    for el in [c for c in section if isinstance(c.tag, str)]:
        cls = _classes(el)
        if el.tag == "span":
            continue
        if "gap" in cls:
            y += Inches(0.2) - GAP
        if "tag" in cls:
            paras = [Para(runs_of(el, True, WHITE), ROLE_SIZE["label"], None, 0, WHITE, True)]
            pad = Emu(15 * 12700)
            text_w = text_width(paras[0].runs[0].text, ROLE_SIZE["label"], True) + 6
            tw = Emu(int(text_w * 12700)) + 2 * pad
            th = paras_height(paras, tw - 2 * pad) + Inches(0.14)
            pill = slide.shapes.add_textbox(LEFT, y, tw, th)
            pill.name = "Tag"  # a filled text box: no corner insets eat the text width
            pill.fill.solid()
            pill.fill.fore_color.rgb = _rgb(GREEN)
            frame = pill.text_frame
            frame.margin_left = frame.margin_right = pad
            frame.margin_top = frame.margin_bottom = Inches(0.07)
            fill_frame(frame, paras)
            y += th + Inches(0.3)
            continue
        h = block(lay, el, LEFT, y, CONTENT_W)
        after = Inches(0.06) if "section" in cls else Inches(0.3) if el.tag in ("h1", "h2") else GAP
        if "note" in cls:
            after = 0
        y += h + after
    footer = [Para([Run(str(number), False, GREY)], ROLE_SIZE["footer"], None, 0, GREY)]
    add_text(slide, footer, W - Inches(1.6), H - Inches(0.45), Inches(1.0), "Footnote number")
    slide.shapes[-1].text_frame.paragraphs[0].alignment = 3  # right
    if section.find(".//span[@class='brand']") is not None:
        brand = [Para([Run("Ration Bolo", False, GREY)], ROLE_SIZE["footer"], None, 0, GREY)]
        add_text(slide, brand, LEFT, H - Inches(0.45), Inches(3.0), "Footnote brand")


def build(html: str, target: Path = TARGET) -> Any:
    doc = lxml.html.fromstring(html)
    sections = doc.xpath("//section[contains(concat(' ', @class, ' '), ' slide ')]")
    prs = Presentation()
    prs.slide_width, prs.slide_height = W, H
    prs.core_properties.title = "Ration Bolo · Jury deck"
    prs.core_properties.author = "Ration Bolo"
    prs.core_properties.last_modified_by = "Ration Bolo"
    for i, section in enumerate(sections, 1):
        draw_slide(prs, section, i)
    prs.save(str(target))
    return prs


# --- checks (run on the saved file, not on the layout code) ------------------------------


def _role(shape_name: str, size: float) -> str:
    if shape_name.startswith("Footnote"):
        return "footnote"
    if shape_name == "Title":
        return "title"
    if shape_name == "Table":
        return "table"
    return "stat" if size >= 40 else "body"


def _frame_paras(frame: Any) -> list[Para]:
    paras = []
    for p in frame.paragraphs:
        runs = [Run(r.text, bool(r.font.bold)) for r in p.runs]
        size = max((r.font.size.pt for r in p.runs if r.font.size), default=0)
        p_pr = p._p.pPr
        bullet = None
        if p_pr is not None and (p_pr.find(qn("a:buChar")) is not None
                                 or p_pr.find(qn("a:buAutoNum")) is not None):  # fmt: skip
            bullet = "•"
        after = p.space_after.pt if p.space_after is not None else 0
        paras.append(Para(runs, size, bullet, after))
    if paras:
        paras[-1].space_after = 0
    return paras


def check(path: Path = TARGET, measure: bool = True) -> list[str]:
    """Every rule the organisers set, checked on the saved file. Returns the problems."""
    prs = Presentation(str(path))
    problems: list[str] = []
    if len(prs.slides) > MAX_SLIDES:
        problems.append(f"{len(prs.slides)} slides (at most {MAX_SLIDES})")
    if abs(prs.slide_width / prs.slide_height - 16 / 9) > 0.01:
        problems.append("slides are not 16:9")
    for n, slide in enumerate(prs.slides, 1):
        bullets, words = 0, 0
        for shape in slide.shapes:
            where = f"slide {n} '{shape.name}'"
            if shape.shape_type == 13:  # picture
                problems.append(f"{where}: a picture; the deck must be text")
            if (shape.left < 0 or shape.top < 0 or shape.left + shape.width > W
                    or shape.top + shape.height > H):  # fmt: skip
                problems.append(f"{where}: outside the slide")
            frames: list[tuple[Any, int, int]] = []
            if shape.has_text_frame:
                f = shape.text_frame
                frames.append((f, shape.width - f.margin_left - f.margin_right,
                               shape.height - f.margin_top - f.margin_bottom))  # fmt: skip
            if shape.has_table:
                tbl = shape.table
                for row in tbl.rows:
                    for i, cell in enumerate(row.cells):
                        cw = tbl.columns[i].width - cell.margin_left - cell.margin_right
                        ch = row.height - cell.margin_top - cell.margin_bottom
                        frames.append((cell.text_frame, cw, ch))
            for frame, fw, fh in frames:
                for p in frame.paragraphs:
                    for r in p.runs:
                        if not r.text.strip():
                            continue
                        if r.font.size is None:
                            problems.append(f"{where}: text without a size")
                            continue
                        size = r.font.size.pt
                        role = _role(shape.name, size)
                        lo, hi = SIZES[role] if shape.name != "Footnote number" else (12, 14)
                        if role != "footnote" and size < 16:
                            problems.append(f"{where}: {size:g} pt text under 16 pt")
                        elif not lo <= size <= hi:
                            problems.append(f"{where}: {size:g} pt outside {lo}–{hi} pt ({role})")
                        if r.font.name != FONT:
                            problems.append(f"{where}: font {r.font.name}, not {FONT}")
                    text = "".join(r.text for r in p.runs)
                    if _frame_paras_bullet(p):
                        bullets += 1
                    if shape.name not in ("Title", "Tag", "Label") and not shape.name.startswith(
                        "Footnote"
                    ):
                        words += len(text.split())
                if measure:
                    need = paras_height(_frame_paras(frame), fw)
                    if need > fh + Emu(12700):
                        over = (need - fh) / 12700
                        problems.append(f"{where}: text overflows its box by {over:.0f} pt")
        if bullets > MAX_BULLETS:
            problems.append(f"slide {n}: {bullets} bullets (at most {MAX_BULLETS})")
        if words > MAX_WORDS:
            problems.append(f"slide {n}: {words} body words (at most {MAX_WORDS})")
    return problems


def _frame_paras_bullet(p: Any) -> bool:
    p_pr = p._p.pPr
    return p_pr is not None and (
        p_pr.find(qn("a:buChar")) is not None or p_pr.find(qn("a:buAutoNum")) is not None
    )


def word_counts(path: Path = TARGET) -> list[int]:
    prs = Presentation(str(path))
    counts = []
    for slide in prs.slides:
        n = 0
        for shape in slide.shapes:
            if shape.name in ("Title", "Tag", "Label") or shape.name.startswith("Footnote"):
                continue
            if shape.has_text_frame:
                n += len(shape.text_frame.text.split())
            if shape.has_table:
                n += sum(len(c.text.split()) for row in shape.table.rows for c in row.cells)
        counts.append(n)
    return counts


def slide_texts(path: Path = TARGET) -> list[str]:
    """All text of each slide, in shape order (tests compare this with a fresh build)."""
    prs = Presentation(str(path))
    out = []
    for slide in prs.slides:
        parts = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                parts.append(shape.text_frame.text)
            if shape.has_table:
                parts.extend(c.text for row in shape.table.rows for c in row.cells)
        out.append("\n".join(p for p in parts if p))
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--video", help="YouTube link (public or unlisted)")
    parser.add_argument("--live", help="live link (no login wall)")
    args = parser.parse_args()
    html, _, _ = _load_build_deck().final_html(args.video, args.live)
    build(html)
    if not carlito_available():
        print("warning: Carlito not installed; text measured with a wider fallback font")
    problems = check()
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    counts = word_counts()
    print(
        f"wrote {TARGET.relative_to(ROOT)}: {len(counts)} slides, 16:9, {FONT}; "
        f"body words per slide {counts}; no overflow, nothing under 16 pt except footnotes"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
