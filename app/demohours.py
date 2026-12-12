"""Demo shop opening hours (F48).

``DEMO_HOURS``: ``standard`` (default: 08:00-12:00 and 16:00-20:00, the spec's pilot
hours) or ``continuous`` (07:00-23:00 with no midday break, for the finale, so a mentor
testing at 14:00 hears a normal open-shop flow). ``DEMO_EVENING_CLOSE`` (HH:MM,
17:00-23:59) moves the closing time in both modes. Read at seed time from the
environment; closed-shop honesty (F46) still applies outside these hours.
"""

from __future__ import annotations

import os
import re

STANDARD, CONTINUOUS = "standard", "continuous"


def mode() -> str:
    return (
        CONTINUOUS if os.environ.get("DEMO_HOURS", "").strip().lower() == CONTINUOUS else STANDARD
    )


def _evening_close() -> str | None:
    value = os.environ.get("DEMO_EVENING_CLOSE", "").strip()
    return value if re.fullmatch(r"(1[7-9]|2[0-3]):[0-5]\d", value) else None


def sessions() -> list[list[str]]:
    close = _evening_close()
    if mode() == CONTINUOUS:
        return [["07:00", close or "23:00"]]
    return [["08:00", "12:00"], ["16:00", close or "20:00"]]


def label(shop_sessions: list[list[str]] | None = None) -> str:
    return ", ".join(f"{a}–{b}" for a, b in (shop_sessions or sessions()))


def status() -> dict[str, object]:
    return {"mode": mode(), "sessions": sessions(), "label": label()}
