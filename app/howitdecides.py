"""The "How it decides" page (F53): the visitor's last call turn by turn, the fallback
ladder with live provider status, the rules in plain words, the data sources with their
freshness, and the build's computed numbers (app/numbers.json, written by
scripts/build_numbers.py, never typed by hand).

The trace comes from the visitor's own demo database (F51 visitor cookie), so two
visitors never see each other's calls. Digits of four or more were masked on saving.
"""

from __future__ import annotations

import json
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import crowd, grievance, levels, slots
from app.clock import now_utc
from app.db import get_db
from app.models import DecisionTrace, DialogueSession, Event, PublicSale, Report

NUMBERS_FILE = Path(__file__).resolve().parent / "numbers.json"
STATIC = Path(__file__).resolve().parent / "static"

router = APIRouter(tags=["how it decides"])


def rules() -> list[dict[str, str]]:
    """The rules that decide, in plain words, with the numbers taken from the code."""
    escalate = grievance.FIRST_ESCALATION.days
    return [
        {"name": "Slots and walk-ins",
         "text": f"The day is cut into {slots.WINDOW_MINUTES}-minute windows. Half of each "
                 "window is kept for people who just walk in, so booking never shuts them out. "
                 f"A booked token is held {slots.LATE_GRACE_MINUTES} minutes past its window."},
        {"name": "One booking per card a month",
         "text": "A card can hold one booking a month. Asking again tells you the slot you "
                 "already have."},
        {"name": "Machine down pauses booking",
         "text": "While the ePoS machine is down, no new bookings are taken on any channel; the "
                 "caller hears the status first and is offered a nearby shop."},
        {"name": "Nothing saved without a yes",
         "text": "Every booking, cancellation, complaint and dealer update is read back. It is "
                 "saved only after a spoken yes (or key 1). When the words are unclear, the app "
                 "asks again with two short examples and never acts on a guess."},
        {"name": "Complaints escalate",
         "text": f"A complaint not resolved in {escalate} days is sent to the officials, with "
                 "a reference number the caller can quote."},
        {"name": "Shop levels 0, 1, 2",
         "text": f"{levels.LEVELS[0]}: cardholder reports and public sales data only. "
                 f"{levels.LEVELS[1]}: the dealer's own updates and the live queue. "
                 f"{levels.LEVELS[2]}: state data as well. Each answer uses the best source "
                 "the shop's level allows."},
        {"name": "When a report is believed",
         "text": f"A cardholder report counts when 2 phones agree within "
                 f"{crowd.AGREE_WINDOW_MIN:.0f} minutes, or when the dealer or a volunteer says "
                 f"it. Reports fade by half every {crowd.HALF_LIFE_MIN:.0f} minutes and are "
                 f"ignored after {crowd.MAX_AGE_MIN / 60:.0f} hours."},
        {"name": "Words to intent",
         "text": "Keyword and fuzzy rules from the state pack map words to one task. A language "
                 "model, when switched on, may only pick from the same closed list of tasks; it "
                 "never writes a reply, computes a wait or sees card or phone numbers."},
    ]  # fmt: skip


def _ago(at: datetime | None, now: datetime) -> str:
    if at is None:
        return "none yet"
    minutes = max(0, int((now - at).total_seconds() // 60))
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    if minutes < 48 * 60:
        return f"{minutes // 60} h ago"
    return f"{minutes // 1440} days ago"


def sources(db: Session, now: datetime) -> list[dict[str, str]]:
    def latest_report(*kinds: str) -> datetime | None:
        q = select(func.max(Report.created_at)).where(Report.source.in_(kinds))
        return db.scalar(q)

    dealer = db.scalar(select(func.max(Event.at)).where(Event.action == "status"))
    sales = db.scalar(select(func.max(PublicSale.observed_at)))
    return [
        {"name": "State data (simulated)", "levels": "Level 2",
         "freshness": "read on every call", "detail": "Shop status and entitlements; a mock "
         "adapter here, the department feed in a real rollout."},
        {"name": "Dealer updates", "levels": "Levels 1 and 2",
         "freshness": _ago(dealer, now), "detail": "Stock and machine status from the "
         "dashboard, the dealer's phone menu or voice."},
        {"name": "Cardholder reports", "levels": "All levels",
         "freshness": _ago(latest_report("caller", "volunteer"), now),
         "detail": "Callers saying rice came, ran out, machine down, or checking in."},
        {"name": "Public sales data (demo fixture)", "levels": "Level 0",
         "freshness": _ago(sales, now), "detail": "Sales counts like the public PDS portal "
         "shows; a fixture here, never fetched from a real portal."},
    ]  # fmt: skip


@lru_cache(maxsize=1)
def _numbers_cached(mtime: float) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(NUMBERS_FILE.read_text("utf-8"))
    return data


def numbers() -> dict[str, Any] | None:
    if not NUMBERS_FILE.exists():
        return None
    return _numbers_cached(NUMBERS_FILE.stat().st_mtime)


def last_call(db: Session, session_id: int | None = None) -> dict[str, Any] | None:
    """The visitor's last call with its traced turns (newest call that has any)."""
    if session_id is None:
        session_id = db.scalar(
            select(DecisionTrace.session_id).order_by(DecisionTrace.id.desc()).limit(1)
        )
    if session_id is None:
        return None
    session = db.get(DialogueSession, session_id)
    rows = db.scalars(
        select(DecisionTrace)
        .where(DecisionTrace.session_id == session_id)
        .order_by(DecisionTrace.id)
    ).all()
    if session is None or not rows:
        return None
    return {
        "session_id": session_id,
        "channel": session.channel,
        "language": session.language,
        "started_at": session.started_at.isoformat() if session.started_at else None,
        "turns": [{**r.data, "at": r.created_at.isoformat()} for r in rows],
    }


@router.get("/how-it-decides", include_in_schema=False)
def page() -> FileResponse:
    return FileResponse(STATIC / "how-it-decides.html")


@router.get("/api/how-it-decides")
def api(session_id: int | None = None, db: Session = Depends(get_db)) -> dict[str, Any]:
    now = now_utc()
    return {
        "last_call": last_call(db, session_id),
        "rules": rules(),
        "sources": sources(db, now),
        "numbers": numbers(),
    }
