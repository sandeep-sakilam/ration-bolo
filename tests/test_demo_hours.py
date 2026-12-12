"""F48: finale demo hours (acceptance check 33)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import clock, demohours
from app.clock import ist_to_utc
from app.config import Settings
from app.main import create_app


def _client(tmp_path: Path) -> TestClient:
    url = f"sqlite:///{tmp_path / 'hours.db'}"
    return TestClient(
        create_app(Settings(_env_file=None, database_url=url, scheduler_enabled=False))
    )  # type: ignore[call-arg]


def _say(c: TestClient, caller: str, lines: list[str]) -> list[str]:
    r = c.post("/api/sim/start", json={"caller": caller}).json()
    out = [r["text"]]
    for line in lines:
        r = c.post(f"/api/sim/{r['session_id']}/text", json={"text": line}).json()
        out.append(r["text"])
    return out


@pytest.fixture
def at_1400(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv("DEMO_EVENING_CLOSE", raising=False)
    clock.freeze(ist_to_utc(date(2026, 11, 27), time(14, 0)))
    yield
    clock.freeze(None)


def test_modes_and_sessions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DEMO_HOURS", raising=False)
    monkeypatch.delenv("DEMO_EVENING_CLOSE", raising=False)
    assert demohours.mode() == "standard"
    assert demohours.sessions() == [["08:00", "12:00"], ["16:00", "20:00"]]
    monkeypatch.setenv("DEMO_HOURS", "continuous")
    assert demohours.sessions() == [["07:00", "23:00"]]
    monkeypatch.setenv("DEMO_EVENING_CLOSE", "22:00")  # keeps working with both
    assert demohours.sessions() == [["07:00", "22:00"]]
    monkeypatch.setenv("DEMO_HOURS", "standard")
    assert demohours.sessions() == [["08:00", "12:00"], ["16:00", "22:00"]]


def test_check33_continuous_open_at_1400(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, at_1400: None
) -> None:
    monkeypatch.setenv("DEMO_HOURS", "continuous")
    c = _client(tmp_path)
    status = c.get("/api/status").json()["demo_hours"]
    assert status == {
        "mode": "continuous",
        "sessions": [["07:00", "23:00"]],
        "label": "07:00–23:00",
    }
    lines = ["Avunu", "Maa shop ki biyyam vachaya?", "Ippudu entha mandi unnaru?"]
    lines += ["Repu poddhuna book cheyyandi", "Avunu", "Naaku 15 kilolu ichharu", "Avunu"]
    replies = _say(c, "lakshmi", lines)
    assert replies[2].startswith("Avunu, biyyam vachindi. Mee kutumbaniki 24 kilolu.")
    assert replies[3].startswith("18 mandi mundu unnaru, sumaru 36 nimishalu.")
    assert replies[4] == "Repu 10:20 ki, sare na?"
    assert replies[5].startswith("Booking ayindi. Mee token B-")
    assert replies[7].startswith("Complaint namodu chesamu: Number C-108-")
    # Machine down: Shop 112 is open in continuous hours, so "go now".
    c.post("/api/dealer/status", json={"machine": "down"})
    offer = _say(c, "lakshmi", ["Avunu", "Maa shop ki biyyam vachaya?", "Avunu"])
    assert "Shop 112" in offer[2] and "ippudu moosi undi" not in offer[2]
    assert offer[3].startswith("Sare, Shop 112. Ippude vellochu")


def test_check33_standard_unchanged_at_1400(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, at_1400: None
) -> None:
    monkeypatch.delenv("DEMO_HOURS", raising=False)
    c = _client(tmp_path)
    assert c.get("/api/status").json()["demo_hours"]["mode"] == "standard"
    c.post("/api/dealer/status", json={"machine": "down"})
    offer = _say(c, "lakshmi", ["Avunu", "Maa shop ki biyyam vachaya?"])
    assert "ippudu moosi undi" in offer[2]  # midday break: closed-shop honesty (F46)
