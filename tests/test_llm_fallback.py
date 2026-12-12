"""F50: language-model understanding fallback (acceptance check 35), with the mock only."""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import llm
from app.models import Token
from app.packs import get_pack
from app.understanding import understand
from tests.test_dialogue import LAKSHMI, Call

UNCLEAR = "zorbex flimmery bandobast"


@pytest.fixture
def mock() -> Iterator[llm.MockFallback]:
    fake = llm.MockFallback(
        {
            UNCLEAR: '{"intent": "book", "day": "tomorrow", "session": "morning", '
            '"confidence": 0.8}',
            "blorp": "not json at all",
            "snarf": '{"intent": "launch_rocket"}',
            "wibble": '{"intent": "complaint", "kilos": 9000}',
        }
    )
    llm.register(fake)
    yield fake
    llm.register(None)


def test_only_called_when_the_rules_are_unsure() -> None:
    pack = get_pack("telangana")
    assert not llm.BaseFallback.needed(understand("Maa shop ki biyyam vachaya?", pack))
    assert not llm.BaseFallback.needed(understand("Avunu", pack))
    assert llm.BaseFallback.needed(understand(UNCLEAR, pack))


def test_check35_fallback_action_needs_read_back_and_yes(
    db: Session, mock: llm.MockFallback
) -> None:
    call = Call(db, LAKSHMI)
    call.say("Avunu")
    r = call.say(UNCLEAR)
    assert r.text == "Repu 10:20 ki, sare na?"
    assert r.understood and r.understood["source"] == "language model fallback"
    assert r.understood["intent"] == "book" and r.understood["confidence"] == 0.8
    assert db.scalars(select(Token).where(Token.channel == "simulator")).first() is None
    assert call.say("Avunu").text.startswith("Booking ayindi.")


@pytest.mark.parametrize("text", ["blorp", "snarf", "wibble"])
def test_check35_invalid_unknown_or_out_of_range_gets_the_clarifying_reply(
    db: Session, mock: llm.MockFallback, text: str
) -> None:
    call = Call(db, LAKSHMI)
    call.say("Avunu")
    r = call.say(text)
    assert "'Biyyam vachaya?' leda 'Slot book cheyyandi'" in r.text
    assert r.understood and r.understood["source"] == "rules"


def test_check35_slow_answer_gets_the_clarifying_reply(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(llm, "TIMEOUT_S", 0.05)
    slow = llm.MockFallback({UNCLEAR: '{"intent": "book"}'}, delay=0.1)
    llm.register(slow)
    try:
        call = Call(db, LAKSHMI)
        call.say("Avunu")
        assert "Slot book cheyyandi" in call.say(UNCLEAR).text
    finally:
        llm.register(None)


def test_check35_no_card_or_phone_digits_are_sent(db: Session, mock: llm.MockFallback) -> None:
    call = Call(db, LAKSHMI)
    call.say("Avunu")
    call.say("zorbex card 1080421 phone +91 90000 04401 flimmery")
    sent = " ".join(m["content"] for msgs in mock.sent for m in msgs if m["role"] == "user")
    assert sent and not re.search(r"\d{4}", sent.replace(" ", ""))


def test_results_are_cached(mock: llm.MockFallback) -> None:
    pack = get_pack("telangana")
    for _ in range(3):
        mock.resolve(UNCLEAR, understand(UNCLEAR, pack), pack)
    assert mock.requests == 1


def test_rules_turns_are_labelled_rules(db: Session) -> None:
    call = Call(db, LAKSHMI)
    call.say("Avunu")
    r = call.say("Maa shop ki biyyam vachaya?")
    assert r.understood is not None
    assert {k: r.understood[k] for k in ("transcript", "intent", "confidence", "source")} == {
        "transcript": "Maa shop ki biyyam vachaya?", "intent": "stock", "confidence": 0.9,
        "source": "rules",
    }  # fmt: skip
    assert r.understood["data"] == ["Dealer's stock status (dealer takes part: Level 1 or 2)"]
    assert r.understood["rule"].startswith("Your family's share = members")


def test_sarvam_adapter_request_shape() -> None:
    import httpx

    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"], seen["key"] = str(request.url), request.headers.get("api-subscription-key")
        seen["body"] = request.read().decode()
        return httpx.Response(
            200, json={"choices": [{"message": {"content": '{"intent": "queue"}'}}]}
        )

    fb = llm.SarvamFallback("test-key", client=httpx.Client(transport=httpx.MockTransport(handler)))
    pack = get_pack("telangana")
    out = fb.resolve(UNCLEAR, understand(UNCLEAR, pack), pack)
    assert out is not None and out.intent == "queue"
    assert seen["url"] == "https://api.sarvam.ai/v2/chat/completions" and seen["key"] == "test-key"
    assert '"sarvam-105b-conversations"' in str(seen["body"])
