"""F54: voice-first completeness: change a booking, dealer updates by voice with a read-back,
voice-only share on the metrics page."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Event as LogEvent
from app.models import Token
from tests.test_dialogue import LAKSHMI, Call


def _booked(call: Call) -> None:
    call.say("Avunu")
    call.say("Repu poddhuna book cheyyandi")
    assert call.say("Avunu").text.startswith("Booking ayindi. Mee token B-036")


def test_change_time_asks_for_the_new_time_after_a_yes(db: Session) -> None:
    call = Call(db, LAKSHMI)
    _booked(call)
    r = call.say("time maarchandi")
    assert r.text == "Repu 10:20 ki mee slot, token B-036, cancel cheyyala?"
    r = call.say("Avunu")
    assert r.text.startswith("Sare, mee slot cancel chesamu.")
    assert "Kotha time cheppandi" in r.text and r.state == "book_when"
    r = call.say("Repu saayantram")
    assert r.text.endswith("sare na?") and r.state == "confirm_booking"
    r = call.say("Avunu")
    assert r.text.startswith("Booking ayindi.")
    statuses = sorted(
        t.status for t in db.scalars(select(Token).where(Token.channel == "simulator"))
    )
    assert statuses == ["booked", "cancelled"]


def test_change_with_the_new_time_in_one_sentence(db: Session) -> None:
    call = Call(db, LAKSHMI)
    _booked(call)
    call.say("change my slot to tomorrow evening")
    r = call.say("Avunu")
    assert r.text.startswith("Sare, mee slot cancel chesamu.") and r.state == "confirm_booking"


def test_change_kept_on_no(db: Session) -> None:
    call = Call(db, LAKSHMI)
    _booked(call)
    call.say("time maarchandi")
    assert call.say("Vaddu").text.startswith("Sare, mee slot alaage untundi.")
    assert db.scalars(select(Token).where(Token.channel == "simulator")).one().status == "booked"


def test_plain_cancel_is_unchanged(db: Session) -> None:
    call = Call(db, LAKSHMI)
    _booked(call)
    call.say("cancel my booking")
    r = call.say("Avunu")
    assert r.text.startswith("Sare, mee slot cancel chesamu.") and r.state == "main"


def _voice(client: TestClient, text: str, pending: dict | None = None) -> dict:  # type: ignore[type-arg]
    body = {"text": text, "pending": pending}
    return client.post("/api/dealer/voice", json=body).json()  # type: ignore[no-any-return]


def test_dealer_stock_arrived_with_kilos_saved_after_yes(client: TestClient, db: Session) -> None:
    client.post("/api/dealer/status", json={"stock": "out"})
    r = _voice(client, "Biyyam vachindi 500 kilolu")
    assert r["confirm"] and r["pending"] == {"intent": "dealer_stock_in", "kilos": 500}
    assert "rice arrived, 500 kilos" in r["message"]
    assert client.get("/api/dealer/overview").json()["shop"]["stock"] == "out"  # not yet
    r = _voice(client, "avunu", r["pending"])
    assert r["saved"] and r["stock"] == "in_stock"
    db.expire_all()
    ev = db.scalars(select(LogEvent).where(LogEvent.action == "stock_kilos")).one()
    assert ev.detail["kilos"] == 500


def test_dealer_machine_down_no_keeps_status(client: TestClient) -> None:
    r = _voice(client, "machine down")
    r = _voice(client, "vaddu", r["pending"])
    assert r["saved"] is False and "Not saved" in r["message"]
    assert client.get("/api/dealer/overview").json()["shop"]["machine"] == "working"
    r = _voice(client, "machine kharab")
    assert _voice(client, "haan", r["pending"])["machine"] == "down"
    r = _voice(client, "machine working")
    assert _voice(client, "yes", r["pending"])["machine"] == "working"


def test_dealer_serve_next_and_how_many_waiting(client: TestClient) -> None:
    before = client.get("/api/dealer/overview").json()["waiting"]
    r = _voice(client, "entha mandi unnaru?")
    assert r["intent"] == "dealer_waiting" and r["waiting"] == before and "confirm" not in r
    r = _voice(client, "next")
    assert r["confirm"] and r["message"].startswith("Serve the next family, token ")
    assert client.get("/api/dealer/overview").json()["waiting"] == before
    r = _voice(client, "avunu", r["pending"])
    assert r["saved"] and r["served"] is not None
    assert client.get("/api/dealer/overview").json()["waiting"] == before - 1


def test_dealer_unclear_words_change_nothing(client: TestClient) -> None:
    r = _voice(client, "hello there")
    assert r["understood"] is False and "Say e.g." in r["message"]
    # A yes with nothing read back saves nothing.
    assert _voice(client, "avunu")["understood"] is False


def test_metrics_share_of_tasks_by_voice_alone(client: TestClient) -> None:
    def call(engine: str) -> None:
        sid = client.post("/api/sim/start", json={"caller": "lakshmi"}).json()["session_id"]
        for text in ("Avunu", "Biyyam unda?", "Ippudu entha mandi unnaru?"):
            client.post(f"/api/sim/{sid}/text", json={"text": text, "engine": engine})

    call("browser")  # spoken: 2 tasks (stock, queue)
    call("text")  # typed: 2 tasks
    voice = client.get("/api/metrics").json()["voice"]
    assert voice["tasks_completed"] == 4 and voice["tasks_by_voice_alone"] == 0.5
