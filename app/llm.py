"""Language-model understanding fallback (F50).

Only when the rules are unsure (no intent, a tie, or low confidence) and only in the main
menu, the caller's words are sent to a language model with the pack's closed list of
intents and slot types. The model may only choose one intent and slots from that list;
code still decides everything (waits, slots, entitlements, tokens) and every action is
read back and saved only after a spoken yes. Card and phone digits are masked before
sending. Invalid JSON, an unknown intent, slots that fail the rules, an error, or more than
2.5 s fall back to the clarifying reply. Results are cached by normalised text.

``LLM_FALLBACK=on`` turns it on; with ``SARVAM_API_KEY`` set the Sarvam adapter is used
(chat completions V2, model ``sarvam-105b-conversations``), otherwise a mock.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections import OrderedDict
from dataclasses import replace
from typing import Any, Protocol

import httpx

from app import reliability
from app.packs import Pack
from app.understanding import Understanding, normalise

TIMEOUT_S = 2.5
CACHE_SIZE = 2048
INTENTS = {
    "stock": "has rice/ration come, is it available, the family's share",
    "queue": "how many people are waiting, how long is the wait",
    "book": "book or reserve a time slot",
    "cancel_booking": "cancel or change an existing slot",
    "complaint": "the caller got less ration than due (give kilos received if said)",
    "report_stock_in": "the caller is at the shop and says rice has arrived",
    "report_stock_out": "the caller is at the shop and says rice is finished",
    "report_machine_down": "the biometric/ePoS machine is not working",
    "report_queue": "the caller says how many people are at the shop now",
    "checkin": "the caller says they are at the shop now",
    "human": "wants to talk to a person, the dealer, an officer or a helpline",
    "info_about": "asks what this service is or who is speaking",
    "info_nfsa": "asks what the food security law entitles a person or family to",
    "info_card": "asks how to get a ration card or add/remove a name",
    "info_complain": "asks how or where to complain officially",
    "end": "wants to end the call",
    "none": "anything else, or not sure",
}
DAYS = {"today", "tomorrow", "day_after"}
SESSIONS = {"morning", "evening"}
_DIGITS = re.compile(r"\+?\d[\d\s-]{3,}\d")


def mask(text: str) -> str:
    """Card and phone numbers never leave the server: any run of 4+ digits is masked."""
    return _DIGITS.sub("[number]", text)


def prompt(text: str) -> list[dict[str, str]]:
    listing = "\n".join(f"- {k}: {v}" for k, v in INTENTS.items())
    system = (
        "You classify one sentence said by a ration-card holder calling an Indian ration "
        "shop helpline (English, Hindi, Hinglish, Telugu, Tenglish or Urdu). Choose exactly "
        "one intent from this closed list:\n" + listing + "\n"
        'Reply with JSON only, no other text: {"intent": "<one of the list>", '
        '"day": "today"|"tomorrow"|"day_after"|null, "session": "morning"|"evening"|null, '
        '"kilos": <integer kilos received>|null, "people": <integer>|null, '
        '"confidence": <0 to 1>}. If unsure, use "none".'
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": mask(text)}]


def validate(raw: str, u: Understanding) -> Understanding | None:
    """Parse and check the model's answer against the closed list and slot rules."""
    match = re.search(r"\{.*\}", raw or "", re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    intent = data.get("intent")
    if intent not in INTENTS or intent == "none":
        return None
    day, session = data.get("day"), data.get("session")
    if day not in DAYS | {None} or session not in SESSIONS | {None}:
        return None
    kilos, people = data.get("kilos"), data.get("people")
    if kilos is not None and not (isinstance(kilos, int) and 0 < kilos <= 100):
        return None
    if people is not None and not (isinstance(people, int) and 0 <= people <= 500):
        return None
    try:
        confidence = max(0.0, min(1.0, float(data.get("confidence", 0.6))))
    except (TypeError, ValueError):
        return None
    numbers = list(u.numbers)
    if people is not None and people not in numbers:
        numbers.append(people)
    return replace(
        u,
        intent=intent,
        intents=[intent],
        scores={intent: 1},
        day=day or u.day,
        session=session or u.session,
        kilos=kilos if kilos is not None else u.kilos,
        numbers=numbers,
        confidence=confidence,
    )


class IntentFallback(Protocol):
    name: str

    def needed(self, u: Understanding) -> bool: ...

    def resolve(self, text: str, u: Understanding, pack: Pack) -> Understanding | None: ...


class BaseFallback:
    name = "base"

    def __init__(self) -> None:
        self.cache: OrderedDict[str, Understanding | None] = OrderedDict()
        self.requests = 0
        self.failures = 0
        self.last_ms = 0.0

    @staticmethod
    def needed(u: Understanding) -> bool:
        """Only when the rules are unsure: no intent (and not a plain yes/no), or a tie."""
        if not u.tokens:
            return False
        if u.intent is None:
            return not (u.yes or u.no)
        return u.confidence < 0.5

    def complete(self, messages: list[dict[str, str]]) -> str | None:  # pragma: no cover
        raise NotImplementedError

    def resolve(self, text: str, u: Understanding, pack: Pack) -> Understanding | None:
        key = " ".join(normalise(text))
        if key in self.cache:
            self.cache.move_to_end(key)
            cached = self.cache[key]
            return replace(cached, text=u.text, tokens=u.tokens) if cached else None
        if not reliability.available("language_model"):
            return None  # breaker open (F51): the clarifying reply
        t0 = time.perf_counter()
        failed = False
        try:
            raw = self.complete(prompt(text))
        except Exception:  # noqa: BLE001 - any provider failure means "ask the caller"
            raw, failed = None, True
        self.last_ms = (time.perf_counter() - t0) * 1000
        self.failures += failed or self.last_ms > TIMEOUT_S * 1000
        reliability.record("language_model", not failed and self.last_ms <= TIMEOUT_S * 1000)
        result = validate(raw, u) if raw is not None and self.last_ms <= TIMEOUT_S * 1000 else None
        self.cache[key] = result
        if len(self.cache) > CACHE_SIZE:
            self.cache.popitem(last=False)
        return result


class MockFallback(BaseFallback):
    """Keyless and in tests: answers come from a table (text → raw model reply); a
    ``delay`` simulates a slow provider. With an empty table it never answers."""

    name = "mock"

    def __init__(self, answers: dict[str, str] | None = None, delay: float = 0.0) -> None:
        super().__init__()
        self.answers = {" ".join(normalise(k)): v for k, v in (answers or {}).items()}
        self.delay = delay
        self.sent: list[list[dict[str, str]]] = []

    def complete(self, messages: list[dict[str, str]]) -> str | None:
        self.sent.append(messages)
        self.requests += 1
        if self.delay:
            time.sleep(self.delay)
        return self.answers.get(" ".join(normalise(messages[-1]["content"])))


class SarvamFallback(BaseFallback):
    """Sarvam chat completions V2 (POST /v2/chat/completions, api-subscription-key header)."""

    name = "sarvam"

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.sarvam.ai",
        model: str = "sarvam-105b-conversations",
        budget: int | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        super().__init__()
        self.api_key, self.base_url, self.model = api_key, base_url.rstrip("/"), model
        self.budget = budget
        self.client = client or httpx.Client(timeout=TIMEOUT_S)

    def complete(self, messages: list[dict[str, str]]) -> str | None:
        if self.budget is not None and self.requests >= self.budget:
            return None  # evaluation budget spent (spec: at most 300 real requests)
        self.requests += 1
        resp = self.client.post(
            f"{self.base_url}/v2/chat/completions",
            headers={"api-subscription-key": self.api_key},
            json={"model": self.model, "messages": messages, "temperature": 0, "max_tokens": 120},
            timeout=TIMEOUT_S,
        )
        resp.raise_for_status()
        choices: list[dict[str, Any]] = resp.json().get("choices") or []
        return str(choices[0]["message"]["content"]) if choices else None


_CURRENT: IntentFallback | None = None


def register(fallback: IntentFallback | None) -> None:
    global _CURRENT
    _CURRENT = fallback


def current() -> IntentFallback | None:
    return _CURRENT


def build_fallback(enabled: bool | None = None, api_key: str | None = None) -> BaseFallback:
    """The adapter for LLM_FALLBACK=on: Sarvam when the key is set, else the mock."""
    key = api_key if api_key is not None else os.environ.get("SARVAM_API_KEY", "")
    if key:
        budget = int(os.environ.get("LLM_CALL_BUDGET", "300"))
        return SarvamFallback(
            key, model=os.environ.get("LLM_MODEL", "sarvam-105b-conversations"), budget=budget
        )
    return MockFallback()
