"""F51: circuit breakers (check 36), per-visitor demo sessions (check 37), watchdog."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from app import clock, reliability
from app.config import Settings
from app.main import create_app
from app.services import Services
from app.speech import pipeline
from app.speech.stt import Transcript
from tests.test_speech import _session


class Flaky:
    def __init__(self, name: str, ok: bool) -> None:
        self.name, self.ok, self.calls = name, ok, 0

    def transcribe(self, wav: bytes, language_hints: list[str]) -> Transcript:
        self.calls += 1
        if self.ok:
            return Transcript(text="biyyam vachaya", engine=self.name)
        return Transcript(text="", engine=self.name, error=f"{self.name}: timeout")


def _services(primary: Flaky, backup: Flaky) -> Services:
    from app.services import build_services

    services = build_services(Settings(_env_file=None, speech_mode="mock"))  # type: ignore[call-arg]
    services.stt_primary, services.stt_backup = primary, backup  # type: ignore[assignment]
    return services


def test_check36_breaker_opens_falls_back_and_recovers(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(pipeline, "to_wav16k", lambda audio: b"wav")
    monkeypatch.setattr(reliability.time, "sleep", lambda s: None)
    wispr, sarvam = Flaky("wispr", ok=False), Flaky("sarvam", ok=True)
    services = _services(wispr, sarvam)
    session = _session()
    for _ in range(3):  # each turn: wispr fails (after one retry), Sarvam answers in the same turn
        heard = pipeline.transcribe(services, session, b"audio")
        assert heard.ok and heard.engine == "sarvam" and heard.notice == "switched_to:sarvam"
    assert reliability.state("stt:wispr") == "degraded"  # 3+ failures within 60 s
    calls = wispr.calls
    heard = pipeline.transcribe(services, session, b"audio")
    assert heard.engine == "sarvam" and wispr.calls == calls and heard.notice is None  # skipped
    clock.freeze(clock.now_utc() + timedelta(minutes=2, seconds=1))
    assert reliability.state("stt:wispr") == "live"  # recovers after 2 minutes


def test_check36_status_shows_degraded(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'r.db'}"
    settings = Settings(_env_file=None, database_url=url, scheduler_enabled=False,  # type: ignore[call-arg]
                        sarvam_api_key="test", wispr_api_key="test")  # fmt: skip
    c = TestClient(create_app(settings))
    for _ in range(3):
        reliability.record("stt:wispr", ok=False)
    status = c.get("/api/status").json()
    stt = next(s for s in status["services"] if s["service"] == "speech_to_text")
    assert stt["state"] == "degraded" and "degraded" in stt["note"]
    assert status["server_speech_to_text"] is True  # Sarvam is still up
    for _ in range(3):
        reliability.record("stt:sarvam", ok=False)
    assert c.get("/api/status").json()["server_speech_to_text"] is False  # → browser speech


def test_breaker_needs_three_failures_within_a_minute() -> None:
    b = reliability.Breaker("x")
    now = clock.now_utc()
    b.record(False, now)
    b.record(False, now + timedelta(seconds=61))
    assert b.available(now + timedelta(seconds=61))
    b.record(False, now + timedelta(seconds=62))
    assert b.record(False, now + timedelta(seconds=63)) or not b.available(
        now + timedelta(seconds=63)
    )


def _visitor_client(tmp_path: Path) -> TestClient:
    url = f"sqlite:///{tmp_path / 'shared.db'}"
    return TestClient(
        create_app(Settings(_env_file=None, database_url=url, scheduler_enabled=False))
    )  # type: ignore[call-arg]


def _book(c: TestClient) -> str:
    r = c.post("/api/sim/start", json={"caller": "lakshmi"}).json()
    for line in ("Avunu", "Repu poddhuna book cheyyandi", "Avunu"):
        r = c.post(f"/api/sim/{r['session_id']}/text", json={"text": line}).json()
    return str(r["text"])


def test_check37_two_visitors_do_not_see_each_other(tmp_path: Path) -> None:
    c = _visitor_client(tmp_path)
    a, b = "aaaaaaaaaaaa1111", "bbbbbbbbbbbb2222"
    c.cookies.set("rb_visitor", a)
    assert _book(c).startswith("Booking ayindi. Mee token B-036")
    c.post("/api/dealer/status", json={"machine": "down"})
    a_view = c.get("/api/dealer/overview").json()
    c.cookies.set("rb_visitor", b)
    b_view = c.get("/api/dealer/overview").json()
    assert a_view["shop"]["machine"] != b_view["shop"]["machine"]
    assert _book(c).startswith("Booking ayindi. Mee token B-036")  # B gets the same scripted flow
    # Requests without the cookie (phone webhooks, tests) use the shared database, untouched.
    c.cookies.clear()
    assert c.get("/api/dealer/overview").json()["shop"]["machine"] == "working"
    # "Shared demo" on: the visitor uses the shared database.
    c.cookies.set("rb_visitor", a)
    c.cookies.set("rb_shared", "1")
    assert c.get("/api/dealer/overview").json()["shop"]["machine"] == "working"


def test_visitor_ids_are_validated(tmp_path: Path) -> None:
    c = _visitor_client(tmp_path)
    c.cookies.set("rb_visitor", "../../etc")
    assert c.get("/api/dealer/overview").status_code == 200  # falls back to the shared database
    assert (
        not list((tmp_path / "visitors").glob("v-*")) if (tmp_path / "visitors").exists() else True
    )


def test_watchdog_checks(tmp_path: Path) -> None:
    from scripts.watch_live import check

    c = _visitor_client(tmp_path)
    problems = check(c)
    assert problems == []
