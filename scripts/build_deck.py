"""Print docs/deck.html to docs/Ration-Bolo-Deck.pdf with Playwright's Chromium.

The deck is real text (judges read the text, not images). Numbers are computed at build
time, never typed by hand: test counts, corpus and load-test results come from
app/numbers.json (`make numbers`, F53), the rest from the code. The build fails if the
PDF has 20 slides or more, is over 10 MB, or if any slide's text overflows (F55).

Usage: python scripts/build_deck.py [--video URL] [--live URL]
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "docs" / "deck.html"
TARGET = ROOT / "docs" / "Ration-Bolo-Deck.pdf"
FALLBACK_CHROMIUM = "/opt/pw-browsers/chromium-1243/chrome-linux64/chrome"
MAX_PAGES = 14  # organisers' finale rule: at most 14 slides (PDF and PowerPoint)
# Market inputs for the adoption estimate: SPEC.md figures and the Round 1 pilot target.
MARKET = {
    "hyderabad_shops": 650,  # SPEC.md: ~650 shops in Hyderabad
    "cards_low": 650_000,  # SPEC.md: 6.5–8.4 lakh ration cards
    "cards_high": 840_000,
    "ward_shops": 10,  # go-to-market: one ward of 10 shops
    "booking_share": 0.30,  # Round 1 pilot target: 30% booking adoption by month 3
}
NUMBERS = ROOT / "app" / "numbers.json"
LIVE_URL = "https://ration-bolo-production.up.railway.app"
VIDEO_URL = "https://youtu.be/NtjL8DGQeFY"
MAX_BYTES = 10 * 1024 * 1024
VIDEO_PLACEHOLDER = "[YouTube link — add before submitting]"
LIVE_PLACEHOLDER = "[Railway URL — add before submitting]"


def _pct(v: float, digits: int = 1) -> str:
    return f"{100 * v:.{digits}f}%"


def targets_status(o: dict, fb: dict | None = None) -> str:  # type: ignore[type-arg]
    """Which of the held-out and wrong-action targets are met, said plainly."""
    if (
        fb
        and o["heldout_accuracy"] < 0.9 <= fb["heldout_accuracy"]
        and not o["wrong_actions"]
        and not fb["wrong_actions"]
    ):
        return (
            "Zero wrong actions is met; the 90% held-out target is met with the language-model "
            f"fallback ({_pct(fb['heldout_accuracy'])}), not by the rules alone "
            f"({_pct(o['heldout_accuracy'])}), and we say so."
        )
    missed = []
    if o["heldout_accuracy"] < 0.9:
        missed.append("the 90% held-out target is not met yet")
    if o["wrong_actions"]:
        missed.append("the zero-wrong-action target is not met yet")
    if not missed:
        return "Both the 90% held-out and the zero-wrong-action targets are met."
    met = "" if o["wrong_actions"] else "The zero-wrong-action target is met; "
    text = "; ".join(missed)
    return (
        met + text if met else text[0].upper() + text[1:]
    ) + "; we report that rather than hide it."


def _hundreds(v: float) -> str:
    return f"{round(v / 100) * 100:,}"


def adoption() -> dict[str, str]:
    """The ward adoption estimate, computed from MARKET (assumptions marked "to verify")."""
    m = MARKET
    per_shop = (m["cards_low"] / m["hyderabad_shops"], m["cards_high"] / m["hyderabad_shops"])
    ward = tuple(c * m["ward_shops"] for c in per_shop)
    booking = tuple(c * m["booking_share"] for c in ward)

    def share(cards: tuple[float, float], p: float) -> str:
        return "–".join(_hundreds(c * p) for c in cards)

    city = (m["cards_low"], m["cards_high"])
    return {
        "CARDS_PER_SHOP": "–".join(_hundreds(v) for v in per_shop),
        "WARD_CARDS": "–".join(_hundreds(v) for v in ward),
        "WARD_BOOKING": "–".join(_hundreds(v) for v in booking),
        # Scenarios by month 3: cautious 10%, likely 20%, pilot target 30% (to verify).
        "WARD_LOW": share(ward, 0.10),
        "WARD_BASE": share(ward, 0.20),
        "WARD_HIGH": share(ward, 0.30),
        # Year 1 in Hyderabad at a cautious 10% of cards (to verify).
        "CITY_YEAR1": share(city, 0.10),
    }


def measured(n: dict) -> dict[str, str]:  # type: ignore[type-arg]
    """Deck values from app/numbers.json, written as [[NAME]] in the deck source."""
    o, lt = n["offscript"], n["loadtest"]
    fb = o.get("with_fallback")
    base = json.loads((ROOT / "docs" / "eval" / "offscript_baseline.json").read_text("utf-8"))
    names = {"en": "English", "hi": "Hindi", "te": "Telugu", "ur": "Urdu", "hard": "hard cases"}
    by_lang = " · ".join(f"{names.get(k, k)} {_pct(v)}" for k, v in o["by_language"].items())
    if fb:
        fallback = (
            f"{_pct(fb['accuracy'])} with it (held-out {_pct(fb['heldout_accuracy'])}, "
            f"{fb['wrong_actions']} wrong actions), used on {_pct(fb['fallback_share'])} "
            f"of turns, added p95 {fb['p95_ms']} ms, {fb['requests']} real requests"
        )
        status = "evaluated on the corpus with the real provider; LLM_FALLBACK=on turns it on"
    else:
        fallback = "not yet evaluated with the real provider"
        status = "built and tested with a mock; not yet evaluated with the real provider"
    return {
        "CORPUS_SIZE": str(o["utterances"]),
        "CORPUS_IN_SCOPE": str(o["in_scope"]),
        "CORPUS_ACCURACY": _pct(o["accuracy"]),
        "HELDOUT_ACCURACY": _pct(o["heldout_accuracy"]),
        "HELDOUT_MET": (
            "met"
            if o["heldout_accuracy"] >= 0.9
            else f"met only with the fallback, {_pct(fb['heldout_accuracy'])}"
            if fb and fb["heldout_accuracy"] >= 0.9
            else "not met yet"
        ),
        "WRONG_ACTIONS": str(o["wrong_actions"]),
        "TARGETS_STATUS": targets_status(o, fb),
        "PITCH_TARGET": (
            f"With the language-model fallback, held-out reaches {_pct(fb['heldout_accuracy'])}."
            if fb
            else "We are short of our 90% held-out target, and the page says so."
        ),
        "BASELINE_ACCURACY": f"{_pct(base['accuracy'])} with {base['wrong_actions']} wrong actions",
        "BY_LANGUAGE": by_lang,
        "BY_LANGUAGE_SHORT": " · ".join(
            f"{names.get(k, k)} {_pct(v, 0)}" for k, v in o["by_language"].items()
        ),
        "FALLBACK_RESULT": fallback,
        "FALLBACK_SHORT": (
            f"held-out {_pct(fb['heldout_accuracy'])}, {fb['wrong_actions']} wrong actions"
            if fb
            else "not yet evaluated"
        ),
        "FALLBACK_HELDOUT": _pct(fb["heldout_accuracy"]) if fb else "not yet evaluated",
        "FALLBACK_STATUS": status,
        "LOADTEST_P95": f"{lt['p95_ms']} ms",
        "LOADTEST_ERRORS": str(lt["errors"]),
        "LOADTEST_MET": "met" if lt["target_met"] else "not met yet",
        **adoption(),
    }


def fill_measured(html: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        html = html.replace("[[" + key + "]]", value)
    left = re.findall(r"\[\[[A-Z0-9_]+\]\]", html)
    if left:
        raise SystemExit(f"unfilled measured values: {sorted(set(left))}")
    return html


TEXTS = {"PITCH.md": "PITCH.md.in", "QA_PREP.md": "QA_PREP.md.in"}
USED = ROOT / "docs" / "jury" / "deck_values.json"  # what the PDF was built with
VOLATILE = ("COMMIT", "APP_LINES")  # change with every commit; not checked for staleness


def jury_text(source: str, values: dict[str, str], numbers: dict[str, str]) -> str:
    text = (ROOT / "docs" / "jury" / source).read_text("utf-8")
    return fill_measured(render(text, values, None, None), numbers)


def write_texts(values: dict[str, str], numbers: dict[str, str]) -> None:
    """docs/PITCH.md and docs/QA_PREP.md from docs/jury/*.md.in, with the same numbers,
    and the values the PDF used (a test checks they match app/numbers.json)."""
    for target, source in TEXTS.items():
        (ROOT / "docs" / target).write_text(jury_text(source, values, numbers), "utf-8")
    used = {k: v for k, v in {**values, **numbers}.items() if k not in VOLATILE}
    USED.write_text(json.dumps(used, indent=1, ensure_ascii=False) + "\n", "utf-8")


def stats() -> dict[str, str]:
    n = json.loads(NUMBERS.read_text("utf-8"))
    unit = n["unit_tests"]["passed"]
    e2e = n["browser_tests"]["passed"]
    loc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "count_loc.py")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    lines = int(loc.strip().splitlines()[-1].split()[-1])
    sys.path.insert(0, str(ROOT))
    from app.packs import load_packs

    packs = load_packs()
    languages = {code for p in packs.values() for code in p.languages}
    sha = (
        subprocess.run(
            ["git", "rev-parse", "--short=7", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        or "unknown"
    )
    checks = len(re.findall(r"^\| \d+ \|", (ROOT / "docs" / "ACCEPTANCE.md").read_text(), re.M))
    return {
        "ACCEPTANCE_CHECKS": str(checks),
        "UNIT_TESTS": str(unit),
        "E2E_FLOWS": str(e2e),
        "APP_LINES": f"{lines:,}",
        "PACK_COUNT": str(len(packs)),
        "LANGUAGE_COUNT": str(len(languages)),
        "COMMIT": sha,
    }


def page_count(pdf: bytes) -> int:
    return len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", pdf))


def check_limits(pdf_path: Path) -> tuple[int, int]:
    data = pdf_path.read_bytes()
    pages, size = page_count(data), len(data)
    if pages > MAX_PAGES or size > MAX_BYTES:
        raise SystemExit(
            f"deck too big: {pages} pages, {size / 1e6:.1f} MB "
            f"(limits {MAX_PAGES} pages, {MAX_BYTES // (1024 * 1024)} MB)"
        )
    return pages, size


def render(html: str, values: dict[str, str], video: str | None, live: str | None) -> str:
    for key, value in values.items():
        html = html.replace("{{" + key + "}}", value)
    left = re.findall(r"\{\{[A-Z_]+\}\}", html)
    if left:
        raise SystemExit(f"unfilled deck values: {sorted(set(left))}")
    if video:
        html = html.replace(VIDEO_PLACEHOLDER, video)
    if live:
        html = html.replace(LIVE_PLACEHOLDER, live)
    return html


def final_html(
    video: str | None = None, live: str | None = None
) -> tuple[str, dict[str, str], dict[str, str]]:
    """The deck with every number filled in: the one source for the PDF and the PowerPoint."""
    values = stats()
    html = render(SOURCE.read_text(encoding="utf-8"), values, video or VIDEO_URL, live or LIVE_URL)
    numbers = measured(json.loads(NUMBERS.read_text("utf-8")))
    return fill_measured(html, numbers), values, numbers


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--video", help="YouTube link (public or unlisted)")
    parser.add_argument("--live", help="live link (no login wall)")
    args = parser.parse_args()
    if args.video and not re.match(r"^https://(www\.)?(youtube\.com|youtu\.be)/", args.video):
        raise SystemExit("--video must be a YouTube link (Vimeo and Drive are rejected)")
    html, values, numbers = final_html(args.video, args.live)
    write_texts(values, numbers)
    with tempfile.TemporaryDirectory() as tmp:
        page_file = Path(tmp) / "deck.html"
        page_file.write_text(html, encoding="utf-8")
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch()
            except Exception:
                browser = p.chromium.launch(executable_path=FALLBACK_CHROMIUM)
            page = browser.new_page()
            page.goto(page_file.as_uri())
            over = page.evaluate(
                "[...document.querySelectorAll('.slide')].map((s, i) => "
                "[i + 1, s.scrollHeight - s.clientHeight]).filter(([, d]) => d > 1)"
            )
            if over:
                raise SystemExit(f"slide text overflows (slide, pixels): {over}")
            page.pdf(
                path=str(TARGET),
                width="13.333in",
                height="7.5in",
                print_background=True,
                prefer_css_page_size=True,
            )
            browser.close()
    pages, size = check_limits(TARGET)
    print(
        f"wrote {TARGET.relative_to(ROOT)}: {pages} pages, {size / 1024:.0f} KB "
        f"(limits {MAX_PAGES} pages, 10 MB) · {values}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
