"""Jury deck as PowerPoint (organisers' finale rules): real text, 16:9, at most 14 slides,
sizes for a laptop and a hall screen, the same content and numbers as the PDF."""

import importlib.util
import re
import sys
from pathlib import Path

import lxml.html
import pytest

ROOT = Path(__file__).resolve().parent.parent
PPTX = ROOT / "docs" / "Ration-Bolo-Deck.pptx"
spec = importlib.util.spec_from_file_location("build_pptx", ROOT / "scripts" / "build_pptx.py")
assert spec and spec.loader
build_pptx = importlib.util.module_from_spec(spec)
sys.modules["build_pptx"] = build_pptx  # dataclasses look their module up by name
spec.loader.exec_module(build_pptx)

LINES = re.compile(r"[\d,]+ lines of application code")  # changes with every app commit


def test_committed_deck_passes_every_rule() -> None:
    # Overflow is measured only where Carlito (Calibri's metrics) is installed.
    problems = build_pptx.check(PPTX, measure=build_pptx.carlito_available())
    assert problems == []


def test_slide_titles_follow_the_html_deck() -> None:
    doc = lxml.html.fromstring((ROOT / "docs" / "deck.html").read_text("utf-8"))
    titles = [h.text_content() for h in doc.xpath("//section//*[self::h1 or self::h2]")]
    texts = build_pptx.slide_texts(PPTX)
    assert len(texts) == len(titles) <= 14
    for text, title in zip(texts, titles, strict=True):
        assert title in text


def test_same_content_and_numbers_as_a_fresh_build(tmp_path: Path) -> None:
    html, _, _ = build_pptx._load_build_deck().final_html()
    fresh = tmp_path / "deck.pptx"
    build_pptx.build(html, fresh)
    expected = [LINES.sub("N lines", t) for t in build_pptx.slide_texts(fresh)]
    committed = [LINES.sub("N lines", t) for t in build_pptx.slide_texts(PPTX)]
    assert committed == expected, "run `make deck`"


def test_check_catches_small_text_and_overflow(tmp_path: Path) -> None:
    from pptx import Presentation
    from pptx.util import Inches, Pt

    prs = Presentation()
    prs.slide_width, prs.slide_height = build_pptx.W, build_pptx.H
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(0.3))
    box.name = "Text"
    run = box.text_frame.paragraphs[0].add_run()
    run.text = "far too much body text for a box this small " * 3
    run.font.size, run.font.name = Pt(14), build_pptx.FONT
    off = slide.shapes.add_textbox(Inches(12), Inches(7), Inches(3), Inches(1))
    off.name = "Text"
    path = tmp_path / "bad.pptx"
    prs.save(str(path))
    problems = " ".join(build_pptx.check(path, measure=True))
    assert "under 16 pt" in problems and "outside the slide" in problems
    assert "overflows" in problems


@pytest.mark.parametrize("role,size,ok", [("body", 20, True), ("table", 18, True),
                                          ("title", 36, True), ("stat", 44, True),
                                          ("footnote", 14, True), ("body", 24, False)])  # fmt: skip
def test_size_bands(role: str, size: int, ok: bool) -> None:
    lo, hi = build_pptx.SIZES[role]
    assert (lo <= size <= hi) is ok
