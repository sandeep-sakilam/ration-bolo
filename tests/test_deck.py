"""Deck rules (F27): FAQ headings, no PIN line, numbers filled at build time, limits."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HTML = (ROOT / "docs" / "deck.html").read_text(encoding="utf-8")
spec = importlib.util.spec_from_file_location("build_deck", ROOT / "scripts" / "build_deck.py")
assert spec and spec.loader
build_deck = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_deck)


@pytest.mark.parametrize(
    "heading",
    [
        "Addressable market",
        "Third-party dependencies: cost and availability risks",
        "Go-to-market plan",
        "Tech stack and why",
    ],
)
def test_faq_headings(heading: str) -> None:
    assert f"<h2>{heading}</h2>" in HTML


def test_no_pin_and_finale_features_present() -> None:
    assert "1234" not in HTML and "PIN (demo)" not in HTML
    for feature in ("Tamil Nadu", "one-time code", "Exotel", "CSV import", "WCAG 2.2 AA"):
        assert feature in HTML


def test_numbers_are_placeholders_filled_at_build() -> None:
    assert "147" not in HTML and "{{UNIT_TESTS}}" in HTML
    values = {
        "ACCEPTANCE_CHECKS": "24",
        "UNIT_TESTS": "9",
        "E2E_FLOWS": "8",
        "APP_LINES": "7",
        "PACK_COUNT": "2",
        "LANGUAGE_COUNT": "5",
        "COMMIT": "abc1234",
    }
    out = build_deck.render(HTML, values, "https://youtu.be/x", "https://live.example")
    assert "{{" not in out and "https://youtu.be/x" in out and "https://live.example" in out
    with pytest.raises(SystemExit):
        build_deck.render(HTML, {}, None, None)


def test_pdf_limits(tmp_path: Path) -> None:
    pdf = ROOT / "docs" / "Ration-Bolo-Deck.pdf"
    pages, size = build_deck.check_limits(pdf)
    assert 1 <= pages <= 30 and size <= 10 * 1024 * 1024
    big = tmp_path / "big.pdf"
    big.write_bytes(b"/Type /Page\n" * 31)
    with pytest.raises(SystemExit):
        build_deck.check_limits(big)


def test_v3_risks_present() -> None:
    for risk in (
        "Level 0 is information, not enforcement",
        "can be wrong or gamed",
        "Public PDS data formats differ",
        "Portability",
        "depend on officials",
    ):
        assert risk in HTML, risk


# --- F55: the jury deck (acceptance check 41) -------------------------------------------

JURY_SECTIONS = (
    "A · Problem and market opportunity",
    "B · Competitive edge and adoption potential",
    "C · Technical depth and relevance",
    "D · Risks and challenges",
)


def _current_values() -> dict[str, str]:
    import json

    numbers = json.loads(build_deck.NUMBERS.read_text("utf-8"))
    values = {**build_deck.stats(), **build_deck.measured(numbers)}
    return {k: v for k, v in values.items() if k not in build_deck.VOLATILE}


def test_check41_four_jury_sections_as_text_under_20_slides() -> None:
    for section in JURY_SECTIONS:
        assert f'<p class="section">{section}</p>' in HTML, section
    slides = HTML.count('<section class="slide">')
    assert slides < 20 and build_deck.MAX_PAGES < 20
    pages, size = build_deck.check_limits(ROOT / "docs" / "Ration-Bolo-Deck.pdf")
    assert pages == slides and size <= 10 * 1024 * 1024


def test_check41_every_number_comes_from_the_build() -> None:
    """The PDF and the texts were built from the current app/numbers.json."""
    import json

    used = json.loads((ROOT / "docs" / "jury" / "deck_values.json").read_text("utf-8"))
    assert used == _current_values(), "run `make numbers && make deck`"
    values = build_deck.stats()
    numbers = build_deck.measured(json.loads(build_deck.NUMBERS.read_text("utf-8")))
    for target, source in build_deck.TEXTS.items():
        expected = build_deck.jury_text(source, values, numbers)
        assert (ROOT / "docs" / target).read_text("utf-8") == expected, target
    # No measured number is typed into the deck source: they are all [[placeholders]].
    for value in ("91.8%", "79.2%", "873 ms"):
        assert value not in HTML


def test_check41_market_figures_not_in_spec_are_marked_to_verify() -> None:
    text = HTML.replace("\n", " ")
    assert text.count("to verify") >= 5
    for figure in ("~80 crore", "~5.5 lakh", "~650 shops", "6.5–8.4 lakh"):
        assert figure in text  # figures from SPEC.md
    assert "₹" not in text.replace("(₹)", "")  # no rupee amount is quoted


def test_pitch_fits_three_minutes_and_qa_has_20_questions() -> None:
    import re

    pitch = (ROOT / "docs" / "PITCH.md").read_text("utf-8")
    spoken = " ".join(line[1:] for line in pitch.splitlines() if line.startswith(">"))
    words = len(re.sub(r"\[[^\]]*\]", "", spoken).split())
    assert 300 <= words <= 420, words
    for criterion in ("criterion 1", "criterion 2", "criterion 3", "criterion 4"):
        assert criterion in pitch
    qa = (ROOT / "docs" / "QA_PREP.md").read_text("utf-8")
    assert len(re.findall(r"^\*\*\d+\. ", qa, flags=re.M)) == 20
