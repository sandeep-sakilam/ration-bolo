"""F56: the finale playbook covers what the spec asks for, and its phrases still work."""

from __future__ import annotations

import re
from pathlib import Path

from app.packs import get_pack
from app.understanding import understand

DOC = (Path(__file__).resolve().parent.parent / "docs" / "FINALE.md").read_text("utf-8")


def test_playbook_sections_and_settings() -> None:
    for heading in (
        "## 1. The 2-minute mentor demo",
        "## 2. Pre-event checklist",
        "## 3. Live-link runbook",
        "## 4. Mentor feedback during the 5-hour sprint",
    ):
        assert heading in DOC
    for item in ("DEMO_HOURS", "continuous", "LLM_FALLBACK", "Reset demo", "watch_live.py",
                 "hotspot", "microphone permission", "How it decides"):  # fmt: skip
        assert item in DOC, item


def test_phrases_in_the_playbook_are_understood() -> None:
    pack = get_pack("telangana")
    expected = {
        "Has rice come at my shop?": "stock",
        "How many people are waiting?": "queue",
        "Book a slot tomorrow morning": "book",
        "Cancel my slot": "cancel_booking",
        "I got only 15 kilos": "complaint",
        "Can I talk to someone?": "human",
        "Mera ration aaya kya?": "stock",
        "Kitne log hain?": "queue",
        "Kal subah book karo": "book",
        "Mujhe 15 kilo mila": "complaint",
        "Biyyam vachaya?": "stock",
        "Entha mandi unnaru?": "queue",
        "Naaku 15 kilolu ichharu": "complaint",
        "time maarchandi": "cancel_booking",
    }
    for phrase, intent in expected.items():
        assert f'"{phrase}"' in DOC, phrase
        assert understand(phrase, pack).intent == intent, phrase
    assert understand("Rice vachinda, kitne log hain?", pack).intents == ["stock", "queue"]
    assert re.search(r"youtu\.be/\w+", DOC)
