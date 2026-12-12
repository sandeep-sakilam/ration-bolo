"""Dialogue engine: one channel-independent state machine. Rules only, no AI.

Input: an event (start, text with language and engine, keypad digit, silence, end).
Output: a Reply with text, language, actions and the next state. The phone line,
WhatsApp and the call simulator are thin wrappers around ``Dialogue.handle``.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import (
    besttime,
    crowd,
    demo,
    grievance,
    incentives,
    levels,
    llm,
    nearby,
    publicpds,
    queue,
    reminders,
    shopstate,
    spoken,
)
from app.clock import fmt_time, ist_today, now_utc, to_ist
from app.config import Settings
from app.models import (
    Card,
    Complaint,
    DecisionTrace,
    DialogueSession,
    Outbox,
    PhoneLink,
    Reminder,
    Shop,
    Token,
    Turn,
    Window,
    mask_phone,
)
from app.packs import Pack, get_pack
from app.understanding import (
    DEALER_STATUS_INTENTS,
    REPORT_INTENTS,
    Understanding,
    dealer_intent,
    understand,
)

EXPLAIN_RULES = {
    "stock": "Your family's share = members × kilos per person from the state pack",
    "queue": "Wait = people ahead × 2 minutes (the shop serves 30 families an hour)",
    "book": (
        "Half of each 20-minute window is kept for walk-ins; one booking per card a month; "
        "booked only after a spoken yes"
    ),
    "cancel_booking": "The slot is read back; cancelled only after a spoken yes",
    "complaint": "Kilos read back; saved after a yes; sent to officials if not resolved in 7 days",
    "report": "Believed when 2 phones agree within 45 minutes; old reports fade after 3 hours",
    "checkin": "Check-ins count people at the shop for the next caller's wait",
    "info": "A fixed answer from the state pack, then what you can do here",
    "human": "A fixed answer from the state pack: the dealer, and the helpline if the pack has one",
    "end": "Polite goodbye with a text summary",
}
EXPLAIN_DATA = {
    ("stock", 1): "Dealer's stock status (dealer takes part: Level 1 or 2)",
    ("stock", 0): "Cardholder reports and public sales data (no partner: Level 0)",
    ("queue", 1): "Today's tokens in the live queue",
    ("queue", 0): "Cardholder reports, check-ins and the shop's usual crowd by hour",
    ("book", 1): "Tomorrow's 20-minute windows and their bookings",
    ("book", 0): "No bookings at Level 0: the shop's usual crowd by hour (best time)",
}  # fmt: skip
# Words that make a cancel a change of time ("change my slot", "time maarchandi", F54).
CHANGE_STEMS = ("chang", "resched", "shift", "move", "postpon", "badal", "badl", "aage",
                "maarch", "march", "tabdeel", "మార్చ", "बदल")  # fmt: skip
_TRACE_DIGITS = re.compile(r"\d{3,}")  # transcripts: card tails and longer
_REPLY_DIGITS = re.compile(r"\d{4,}")  # replies keep 3-digit tokens like B-036
INFO_INTENTS = frozenset({"info_about", "info_nfsa", "info_card", "info_complain", "human"})

MAX_OFFERS = 3  # the first offer plus up to two more
CODE_TTL = timedelta(minutes=10)
CODE_ATTEMPTS = 3
MENU = {"1": "stock", "2": "queue", "3": "book", "4": "complaint"}
CHECKIN_KEY = "9"  # "I'm at the shop"
YES_KEY, NO_KEY = "1", "2"

Sender = Callable[[str, str, str], None]  # (channel, phone_e164, body)


def outbox_sender(db: Session) -> Sender:
    """Default sender: every message goes to the outbox as a mock send."""

    def send(channel: str, phone: str, body: str) -> None:
        db.add(Outbox(channel=channel, to_masked=mask_phone(phone), body=body, status="mock"))

    return send


@dataclass
class Event:
    kind: str  # start | text | digit | silence | end
    text: str = ""
    language: str | None = None
    engine: str = "text"
    confidence: float | None = None


@dataclass
class Reply:
    session_id: int
    text: str
    gloss: str
    language: str
    state: str
    ended: bool = False
    expect: str = "speech"  # speech | yes_no | digits | menu
    actions: list[dict[str, Any]] = field(default_factory=list)
    menu: list[dict[str, str]] | None = None
    engine: str = "primary"
    audio_id: str | None = None
    understood: dict[str, Any] | None = None  # what the rules (or the fallback) understood


@dataclass(frozen=True)
class Word:
    """A display word (today, tomorrow, morning, evening) rendered in each reply language."""

    key: str


@dataclass(frozen=True)
class SpokenTime:
    """An advice time, rendered per reply language as a part-of-day phrase (F41)."""

    kind: str  # advice | before | after | at | at_hour | earlier | opens
    hour: int
    session_starts: tuple[int, ...] = ()
    minute: int = 0
    day: str = ""  # earlier: today | yesterday; opens: today | tomorrow (F46)


@dataclass(frozen=True)
class Part:
    """A phrase used inside another phrase ("{items}", "{what}"), rendered per language."""

    key: str
    values: tuple[tuple[str, object], ...] = ()


class _Out:
    """Collects reply parts as (phrase key, values) so text and gloss stay in step."""

    def __init__(self, pack: Pack, language: str) -> None:
        self.pack, self.language = pack, language
        self.parts: list[tuple[str, dict[str, object]]] = []
        self.actions: list[dict[str, Any]] = []
        self.expect = "speech"
        self.menu: list[dict[str, str]] | None = None
        self.understood: dict[str, Any] | None = None
        self.keypad: str | None = None  # keys pressed this turn, for the decision trace
        self.started = time.perf_counter()

    def say(self, key: str, **values: object) -> None:
        self.parts.append((key, values))

    def render(self, language: str) -> str:
        def value(v: object) -> object:
            if isinstance(v, Word):
                return self.pack.display(v.key, language)
            if isinstance(v, SpokenTime):
                if v.kind == "advice":
                    return spoken.advice_when(self.pack, language, v.hour, list(v.session_starts))
                if v.kind == "earlier":
                    return spoken.earlier(self.pack, language, v.day, v.hour)
                if v.kind == "opens":
                    return spoken.opens(self.pack, language, v.day, v.hour)
                return spoken.say(self.pack, language, v.kind, v.hour, v.minute)
            if isinstance(v, Part):
                return self.pack.phrase(v.key, language, **dict(v.values))
            if isinstance(v, list):
                return ", ".join(str(value(x)) for x in v)
            return v

        def sentence(text: str) -> str:
            return text[:1].upper() + text[1:]

        return " ".join(
            sentence(self.pack.phrase(k, language, **{n: value(v) for n, v in vals.items()}))
            for k, vals in self.parts
        )


class Dialogue:
    def __init__(
        self,
        db: Session,
        send: Sender | None = None,
        verify_links: bool = True,
        demo_mode: bool = False,
        reporter_salt: str = "ration-bolo-reporter-salt",
        settings: Settings | None = None,
    ) -> None:
        self.db = db
        self.send = send or outbox_sender(db)
        self.verify_links = verify_links
        self.demo_mode = demo_mode
        self.reporter_salt = reporter_salt
        self.settings = settings

    # --- sessions ---------------------------------------------------------

    def start_session(
        self,
        channel: str,
        phone: str | None,
        state_pack: str = "telangana",
        external_id: str | None = None,
    ) -> DialogueSession:
        pack = get_pack(state_pack)
        session = DialogueSession(
            channel=channel,
            phone_e164=phone,
            phone_masked=mask_phone(phone),
            state_pack=state_pack,
            language=pack.default_language,
            state="start",
            data={},
            external_id=external_id,
            started_at=now_utc(),
            last_activity_at=now_utc(),
        )
        self.db.add(session)
        self.db.flush()
        return session

    def handle(self, session: DialogueSession, event: Event) -> Reply:
        if self.demo_mode:
            demo.apply_auto_restore(self.db)
            demo.refresh_demo_reports(self.db)
        pack = get_pack(session.state_pack)
        session.last_activity_at = now_utc()
        out = _Out(pack, session.language)
        if session.state == "ended":
            out.say("goodbye")
            return self._finish(session, out, ended=True)
        if event.kind == "start":
            self._start(session, out)
        elif event.kind == "end":
            return self._end(session, out, silent=True)
        elif event.kind == "silence":
            session.silences += 1
            self._log_caller(session, "", event, understood=False)
            if session.silences >= 2:
                out.say("goodbye")
                return self._end(session, out)
            out.say("silence")
        else:
            session.silences = 0
            if event.kind == "digit":
                self._log_caller(session, f"[keypad {event.text}]", event, understood=True)
                out.keypad = event.text.strip()[:20]
                self._digit(session, event.text.strip(), out)
            else:
                u = understand(event.text, pack)
                source, fallback_ms = "rules", None
                fallback = llm.current()
                if (
                    fallback is not None
                    and session.state in ("main", "menu")
                    and fallback.needed(u)
                ):
                    t0 = time.perf_counter()
                    better = fallback.resolve(event.text, u, pack)
                    fallback_ms = round((time.perf_counter() - t0) * 1000)
                    if better is not None:
                        u, source = better, "language model fallback"
                out.understood = {
                    "transcript": event.text,
                    "intent": u.intent,
                    "intents": list(u.intents),
                    "yes": u.yes,
                    "no": u.no,
                    "slots": {"day": u.day, "session": u.session, "kilos": u.kilos,
                              "numbers": u.numbers[:4]},
                    "confidence": round(u.confidence, 2) if u.intent else None,
                    "source": source,
                    "fallback_ms": fallback_ms,
                    "engine": event.engine or "text",
                }  # fmt: skip
                self._log_caller(session, event.text, event, understood=u.understood)
                if u.switch_to:
                    self._switch_language(session, u.switch_to, out)
                    if not u.intent and session.state == "main":
                        out.say("how_help")
                else:
                    self._speech(session, u, out)
        if session.state == "ended":
            return self._end(session, out)
        return self._finish(session, out)

    def _explain(self, session: DialogueSession, out: _Out) -> None:
        """The data read and the rule that decided, for the "What I understood" drawer and
        the "How it decides" trace (F52, F53). Plain words, no jargon."""
        if out.understood is None:
            return
        intent = out.understood.get("intent")
        kinds = {a.get("type") for a in out.actions}
        level = None
        if session.card_id:
            level = levels.effective_level(self.db, self._card(session).shop)
        data: list[str] = []
        if "nearby_offer" in kinds or "nearby_accepted" in kinds:
            data.append("Nearby shops: distance, open hours, stock reports, expected wait")
            rule = ("One Nation One Ration Card: shops open now first, then confirmed rice, "
                    "shorter wait, nearer")  # fmt: skip
        elif intent is None and not (out.understood.get("yes") or out.understood.get("no")):
            rule = "Not sure: ask again with two short examples; never act on a guess"
        elif intent is None:
            rule = "Your yes or no to the read-back; nothing is saved without a yes"
        else:
            rule = EXPLAIN_RULES.get(intent, EXPLAIN_RULES.get(intent.split("_")[0], ""))
        if intent in ("stock", "queue", "book") and level is not None:
            data.append(EXPLAIN_DATA.get((intent, min(level, 1)), ""))
        elif intent in ("complaint", "book", "cancel_booking"):
            data.append("Your card's entitlement and today's or tomorrow's bookings")
        elif intent and intent.startswith("report"):
            data.append("Cardholder reports in the last 3 hours")
        elif intent and (intent.startswith("info") or intent == "human"):
            data.append("Fixed answers in the state pack")
        out.understood = {**out.understood, "data": [d for d in data if d], "rule": rule,
                          "level": level}  # fmt: skip

    # --- event handlers ---------------------------------------------------

    def _start(self, session: DialogueSession, out: _Out) -> None:
        dealer_of = incentives.dealer_shop(self.db, session.phone_e164, self.reporter_salt)
        if dealer_of is not None:
            # A registered dealer phone gets the dealer menu (F37).
            session.state_pack = dealer_of.state_pack
            session.data = {**session.data, "dealer_shop": dealer_of.id}
            out.say("greeting")
            out.say("dealer_menu")
            self._goto(session, "dealer_menu", out)
            return
        out.say("greeting")
        cards = self._linked_cards(session.phone_e164)
        if len(cards) == 1:
            card = cards[0]
            self._set_card(session, card, out)
            self._status_alerts(card.shop, out, session)
            out.say("confirm_card", last4=card.last4)
            self._goto(session, "confirm_card", out)
        elif len(cards) > 1:
            session.data = {**session.data, "cards": [c.id for c in cards]}
            shops = {c.shop_id for c in cards}
            if len(shops) == 1:
                self._status_alerts(cards[0].shop, out, session)
            out.say("which_card", count=len(cards), options=", ".join(_card_labels(cards)))
            self._goto(session, "choose_card", out)
        else:
            out.say("ask_card_digits")
            self._goto(session, "ask_digits", out)

    def _digit(self, session: DialogueSession, key: str, out: _Out) -> None:
        state = session.state
        if state == "dealer_menu" and key in incentives.DEALER_KEYS:
            self._dealer_update(session, incentives.DEALER_KEYS[key], out)
        elif state in ("main", "menu") and key == CHECKIN_KEY:
            session.failures = 0
            self._checkin(session, out)
        elif state in ("main", "menu") and key in MENU:
            session.failures = 0
            self._intent(session, MENU[key], None, out)
        elif state == "choose_card":
            self._choose_card(session, key, out)
        elif state == "ask_digits" and len(key.strip("#*")) >= 4:
            self._read_back_digits(session, key.strip("#*"), out)
        elif state in _YES_NO_STATES and key in (YES_KEY, NO_KEY):
            fake = Understanding(text=key, tokens=[key], yes=key == YES_KEY, no=key == NO_KEY)
            self._speech(session, fake, out)
        else:
            self._failure(session, out)

    def _speech(self, session: DialogueSession, u: Understanding, out: _Out) -> None:
        handler = getattr(self, f"_in_{session.state}", None)
        handled = handler(session, u, out) if handler else False
        if handled:
            session.failures = 0
        else:
            self._failure(session, out)

    # --- per-state speech handlers (return False when not understood) ------

    def _in_confirm_card(self, session: DialogueSession, u: Understanding, out: _Out) -> bool:
        if u.no:
            session.card_id = None
            out.say("ask_card_digits")
            self._goto(session, "ask_digits", out)
            return True
        if u.yes:
            out.say("how_help")
            self._goto(session, "main", out)
            return True
        if u.intent:  # going straight to a question counts as a yes
            self._goto(session, "main", out)
            return self._in_main(session, u, out)
        return False

    def _in_choose_card(self, session: DialogueSession, u: Understanding, out: _Out) -> bool:
        if not u.digits:
            return False
        return self._choose_card(session, u.digits, out)

    def _choose_card(self, session: DialogueSession, digits: str, out: _Out) -> bool:
        cards = [self.db.get_one(Card, i) for i in session.data.get("cards", [])]
        if len(digits) < 4 and digits.isdigit() and 1 <= int(digits) <= len(cards):
            matches = [cards[int(digits) - 1]]
        else:
            matches = [c for c in cards if len(digits) >= 4 and c.digits.endswith(digits)]
        if len(matches) != 1:
            out.say("which_card", count=len(cards), options=", ".join(_card_labels(cards)))
            out.expect = "digits"
            return False
        self._set_card(session, matches[0], out)
        out.say("how_help")
        self._goto(session, "main", out)
        return True

    def _in_ask_digits(self, session: DialogueSession, u: Understanding, out: _Out) -> bool:
        if len(u.digits) < 4:
            return False
        self._read_back_digits(session, u.digits, out)
        return True

    def _read_back_digits(self, session: DialogueSession, digits: str, out: _Out) -> None:
        session.data = {**session.data, "digits": digits}
        out.say("read_back_digits", digits=" ".join(digits))
        self._goto(session, "confirm_digits", out)

    def _in_confirm_digits(self, session: DialogueSession, u: Understanding, out: _Out) -> bool:
        if len(u.digits) >= 4 and not u.yes:
            self._read_back_digits(session, u.digits, out)
            return True
        if u.no:
            out.say("ask_card_digits")
            self._goto(session, "ask_digits", out)
            return True
        if not u.yes:
            return False
        digits = session.data.get("digits", "")
        card = self._card_by_digits(digits)
        if card is None:
            out.say("card_not_found")
            self._goto(session, "ask_digits", out)
            return True
        if session.phone_e164:
            exists = self.db.scalars(
                select(PhoneLink).where(
                    PhoneLink.phone_e164 == session.phone_e164, PhoneLink.card_id == card.id
                )
            ).first()
            if not exists:
                link = PhoneLink(
                    phone_e164=session.phone_e164, card_id=card.id, source="self_registered"
                )
                self.db.add(link)
                self.db.flush()
                out.actions.append({"type": "phone_linked", "last4": card.last4})
                if self.verify_links:
                    self._set_card(session, card, out)
                    out.say("card_linked", last4=card.last4)
                    self._send_code(session, link, out)
                    return True
        self._set_card(session, card, out)
        out.say("card_linked", last4=card.last4)
        self._ready(session, out)
        return True

    def _ready(self, session: DialogueSession, out: _Out) -> None:
        self._status_alerts(self._card(session).shop, out, session)
        out.say("how_help")
        self._goto(session, "main", out)

    # --- phone link verification by one-time code ---------------------------

    def _send_code(self, session: DialogueSession, link: PhoneLink, out: _Out) -> None:
        code = f"{secrets.randbelow(10000):04d}"
        expires = now_utc() + CODE_TTL
        session.data = {
            **session.data,
            "verify": {
                "link_id": link.id,
                "hash": _code_hash(code, link.id),
                "tries": 0,
                "expires": expires.isoformat(),
            },
        }
        pack = get_pack(session.state_pack)
        body = pack.phrase("sms_code", session.language, code=code)
        if session.phone_e164:
            channel = "whatsapp" if session.channel == "whatsapp" else "sms"
            self.send(channel, session.phone_e164, body)
        out.say("code_sent")
        out.actions.append({"type": "code_sent"})
        self._goto(session, "verify_code", out)

    def _in_verify_code(self, session: DialogueSession, u: Understanding, out: _Out) -> bool:
        info = dict(session.data.get("verify", {}))
        if u.no or u.intent or not info:
            self._goto(session, "main", out)  # skipped: the link stays self-registered
            if u.intent and not u.no:
                return self._in_main(session, u, out)
            self._ready(session, out)
            return True
        if len(u.digits) != 4:
            return False
        expired = now_utc() > datetime.fromisoformat(info["expires"])
        given = _code_hash(u.digits, int(info["link_id"]))
        if not expired and secrets.compare_digest(given, info["hash"]):
            link = self.db.get_one(PhoneLink, info["link_id"])
            link.source = "verified"
            out.say("code_ok")
            out.actions.append({"type": "phone_verified"})
            self._ready(session, out)
            return True
        info["tries"] = int(info["tries"]) + 1
        session.data = {**session.data, "verify": info}
        if expired or info["tries"] >= CODE_ATTEMPTS:
            self._ready(session, out)
        else:
            out.say("code_wrong")
        return True

    def _in_main(self, session: DialogueSession, u: Understanding, out: _Out) -> bool:
        if u.intent == "checkin":
            self._checkin(session, out)
            return True
        if u.intent in ("broadcast_optin", "broadcast_optout"):
            card = self._card(session)
            channel = "whatsapp" if session.channel == "whatsapp" else "call"
            opt_in = u.intent == "broadcast_optin"
            incentives.opt(self.db, card.id, card.shop_id, channel, opt_in)
            out.say("optin_saved" if opt_in else "optout_saved")
            out.actions.append({"type": "broadcast_optin" if opt_in else "broadcast_optout"})
            out.say("anything_else")
            self._goto(session, "main", out)
            return True
        if u.intent == "grievance_ref" or ("grievance_ref" in u.scores and u.digits):
            self._reference(session, u, out)
            return True
        if u.intent in REPORT_INTENTS:
            self._report(session, u, out)
            return True
        if u.intent in INFO_INTENTS:
            self._info(session, u.intent, out)
            return True
        if u.intent == "cancel_booking":
            self._cancel_booking(session, out, u)
            return True
        if len(u.intents) > 1 and self._combined(session, u, out):
            return True
        if u.intent:
            self._intent(session, u.intent, u, out)
            return True
        if u.no:
            out.say("goodbye")
            self._goto(session, "ended", out)
            return True
        if u.yes:
            out.say("how_help")
            return True
        if u.numbers and session.state == "menu":
            key = str(u.numbers[0])
            if key in MENU:
                self._intent(session, MENU[key], None, out)
                return True
        return False

    _in_menu = _in_main

    # --- general answers, cancelling, two in one (F49) ---------------------------------

    def _info(self, session: DialogueSession, intent: str, out: _Out) -> None:
        """Short fixed answers from the pack; each offers what the caller can do here."""
        pack = get_pack(session.state_pack)
        queue.log_event(self.db, session.channel, "intent", f"session:{session.id}", intent=intent)
        if intent == "info_nfsa":
            nfsa = pack.raw.get("nfsa", {})
            out.say("info_nfsa", nfsa_kg=nfsa.get("kg_per_person", 5),
                    aay_kg=nfsa.get("antyodaya_kg_per_family", 35),
                    kg=pack.raw["kg_per_person"].get("rice", 5))  # fmt: skip
        elif intent == "human":
            helpline = (pack.raw.get("grievance") or {}).get("helpline_number")
            if helpline:
                out.say("human_helpline", helpline=helpline)
            else:
                out.say("human")
            out.actions.append({"type": "human_requested"})
        else:
            out.say(intent)
        self._goto(session, "main", out)
        out.say("anything_else")

    def _cancel_booking(
        self, session: DialogueSession, out: _Out, u: Understanding | None = None
    ) -> None:
        """Read the caller's next booking back; it is cancelled only after a spoken yes.
        "Change my time" / "time maarchandi" then asks for the new time (F54)."""
        change = u is not None and any(t.startswith(CHANGE_STEMS) for t in u.tokens)
        card = self._card(session)
        token = self.db.scalars(
            select(Token)
            .where(
                Token.card_id == card.id,
                Token.kind == "booked",
                Token.status == "booked",
                Token.date >= ist_today(),
            )  # fmt: skip
            .order_by(Token.date, Token.token_no)
        ).first()
        if token is None:
            out.say("no_booking")
            self._goto(session, "main", out)
            self._anything_else(session, out)
            return
        window = self.db.get(Window, token.window_id) if token.window_id else None
        session.data = {**session.data, "cancel_token": token.id}
        if change and u is not None:
            session.data = {**session.data, "rebook": {"day": u.day, "session": u.session}}
        out.say(
            "cancel_confirm",
            day=self._day_label(token.date),
            time=fmt_time(window.start_time) if window else "",
            token=f"B-{token.token_no:03d}",
        )
        self._goto(session, "confirm_cancel", out)

    def _in_confirm_cancel(self, session: DialogueSession, u: Understanding, out: _Out) -> bool:
        token_id = session.data.get("cancel_token")
        if u.yes and not u.no and token_id:
            token = self.db.get(Token, int(token_id))
            if token is not None and token.status == "booked":
                token.status = "cancelled"
                for reminder in self.db.scalars(
                    select(Reminder).where(
                        Reminder.token_id == token.id, Reminder.status == "pending"
                    )
                ):
                    reminder.status = "cancelled"
                queue.log_event(self.db, session.channel, "booking_cancelled", f"token:{token.id}")
                out.actions.append(
                    {"type": "booking_cancelled", "token": f"B-{token.token_no:03d}"}
                )
            out.say("cancelled")
            rebook = session.data.get("rebook")
            if isinstance(rebook, dict):
                session.data = {
                    k: v for k, v in session.data.items() if k not in ("cancel_token", "rebook")
                }
                if rebook.get("day") or rebook.get("session"):
                    self._plan_booking(session, rebook.get("day"), rebook.get("session"), out)
                else:
                    out.say("rebook_ask")
                    self._goto(session, "book_when", out)
                return True
        elif u.no:
            out.say("cancel_kept")
        else:
            return self._in_main(session, u, out)
        session.data = {
            k: v for k, v in session.data.items() if k not in ("cancel_token", "rebook")
        }
        self._goto(session, "main", out)
        self._anything_else(session, out)
        return True

    def _combined(self, session: DialogueSession, u: Understanding, out: _Out) -> bool:
        """Two requests in one sentence, answered in the order said, within the length
        budget: stock in one sentence, the queue in one, then a booking if asked."""
        card = self._card(session)
        shop = card.shop
        if not levels.takes_bookings(self.db, shop):
            return False
        for intent in u.intents:
            if intent == "stock":
                kg = queue.entitlement_grams(card) // 1000
                out.say("stock_yes_short" if shop.status_stock == "in_stock" else "stock_no", kg=kg)
            elif intent == "queue":
                info = queue.people_ahead_now(self.db, shop)
                out.say("queue", ahead=info.ahead, minutes=info.minutes) if info.ahead else out.say(
                    "queue_empty"
                )
            elif intent == "book":
                out.actions.append({"type": "two_in_one", "intents": u.intents})
                self._intent(session, "book", u, out)
                return True
        out.actions.append({"type": "two_in_one", "intents": u.intents})
        self._goto(session, "main", out)
        self._anything_else(session, out)
        return True

    def _in_book_when(self, session: DialogueSession, u: Understanding, out: _Out) -> bool:
        if u.day or u.session:
            self._plan_booking(session, u.day, u.session, out)
            return True
        if u.no:
            out.say("anything_else")
            self._goto(session, "main", out)
            return True
        return self._in_main(session, u, out)

    def _in_confirm_booking(self, session: DialogueSession, u: Understanding, out: _Out) -> bool:
        offer = dict(session.data.get("offer", {}))
        if (u.day or u.session) and not u.yes:
            self._plan_booking(session, u.day or offer.get("day"), u.session, out)
            return True
        if u.yes:
            self._confirm_booking(session, offer, out)
            return True
        if u.no:
            tried = list(offer.get("tried", []))
            day = date.fromisoformat(offer["day"])
            nxt = queue.offers(
                self.db, self._booking_shop(session), day, offer.get("session"), exclude=set(tried)
            )
            if len(tried) < MAX_OFFERS and nxt:
                self._offer(session, nxt[0], offer.get("session"), tried, out)
            else:
                out.say("ask_other")
                self._goto(session, "book_when", out)
            return True
        return False

    def _in_ask_kg(self, session: DialogueSession, u: Understanding, out: _Out) -> bool:
        kg = u.kilos if u.kilos is not None else (u.numbers[0] if u.numbers else None)
        if kg is None:
            return False
        self._complaint_amount(session, kg, out)
        return True

    def _in_confirm_kg(self, session: DialogueSession, u: Understanding, out: _Out) -> bool:
        if u.numbers and not u.yes:
            return self._in_ask_kg(session, u, out)
        if u.no:
            out.say("ask_kg")
            self._goto(session, "ask_kg", out)
            return True
        if not u.yes:
            return False
        card = self._card(session)
        kg = int(session.data["complaint_kg"])
        complaint = queue.file_complaint(self.db, card, kg * 1000, session.channel)
        out.say("complaint_filed", complaint_no=complaint.complaint_no)
        out.actions.append(
            {
                "type": "complaint_filed",
                "complaint_no": complaint.complaint_no,
                "kg_received": kg,
                "kg_due": complaint.grams_due // 1000,
            }
        )
        self._summary(session, f"Complaint {complaint.complaint_no}")
        routed = grievance.file(
            self.db,
            complaint,
            session.language,
            session.phone_e164,
            session.channel,
            self.send,
            self.settings,
        )
        out.actions.append({"type": "grievance_routed", "channel": routed.channel})
        if routed.channel != "mock" and session.phone_e164:
            out.say("grievance_sent", via="WhatsApp" if session.channel == "whatsapp" else "SMS")
        pack = get_pack(card.state_pack)
        if grievance.helpline_available(pack, self.settings, session.channel):
            session.data = {**session.data, "helpline_for": complaint.complaint_no}
            out.say("helpline_offer")
            self._goto(session, "helpline_offer", out)
            return True
        out.say("anything_else")
        self._goto(session, "main", out)
        return True

    # --- official complaint routing (F35) -------------------------------------------

    def _in_helpline_offer(self, session: DialogueSession, u: Understanding, out: _Out) -> bool:
        if u.yes:
            pack = get_pack(session.state_pack)
            number = grievance.contacts(pack, self.settings).helpline
            out.say("helpline_connecting", complaint_no=session.data.get("helpline_for", ""))
            out.actions.append({"type": "dial", "number": number})
            self._goto(session, "ended", out)
            return True
        if u.no or u.intent:
            self._goto(session, "main", out)
            if u.intent:
                return self._in_main(session, u, out)
            out.say("anything_else")
            return True
        return False

    def _open_complaint(self, session: DialogueSession) -> Complaint | None:
        return self.db.scalars(
            select(Complaint)
            .where(Complaint.card_id == session.card_id, Complaint.status == "open")
            .order_by(Complaint.id.desc())
        ).first()

    def _reference(self, session: DialogueSession, u: Understanding, out: _Out) -> None:
        if self._open_complaint(session) is None:
            out.say("no_open_complaint")
            out.say("anything_else")
            self._goto(session, "main", out)
            return
        if len(u.digits) >= 4:
            self._read_back_reference(session, u.digits, out)
        else:
            out.say("ask_reference")
            self._goto(session, "ask_reference", out)

    def _read_back_reference(self, session: DialogueSession, ref: str, out: _Out) -> None:
        session.data = {**session.data, "reference": ref}
        out.say("reference_readback", ref=" ".join(ref))
        self._goto(session, "confirm_reference", out)

    def _in_ask_reference(self, session: DialogueSession, u: Understanding, out: _Out) -> bool:
        if len(u.digits) < 4:
            return False
        self._read_back_reference(session, u.digits, out)
        return True

    def _in_confirm_reference(self, session: DialogueSession, u: Understanding, out: _Out) -> bool:
        if len(u.digits) >= 4 and not u.yes:
            self._read_back_reference(session, u.digits, out)
            return True
        if u.no:
            out.say("ask_reference")
            self._goto(session, "ask_reference", out)
            return True
        if not u.yes:
            return False
        complaint = self._open_complaint(session)
        if complaint is not None:
            grievance.record_reference(self.db, complaint, str(session.data.get("reference")))
            out.say("reference_saved", complaint_no=complaint.complaint_no)
            out.actions.append({"type": "reference_saved", "complaint_no": complaint.complaint_no})
        out.say("anything_else")
        self._goto(session, "main", out)
        return True

    # --- intents ------------------------------------------------------------

    def _intent(
        self, session: DialogueSession, intent: str, u: Understanding | None, out: _Out
    ) -> None:
        card = self._card(session)
        shop = card.shop
        kg_due = queue.entitlement_grams(card) // 1000
        queue.log_event(self.db, session.channel, "intent", f"session:{session.id}", intent=intent)
        if intent in ("stock", "queue", "book") and not levels.takes_bookings(self.db, shop):
            self._level0(session, intent, out, asked=(u.day, u.session) if u else None)
            return
        if intent == "stock":
            self._status_alerts(shop, out, session)  # only if it changed since the greeting
            out.say("stock_yes" if shop.status_stock == "in_stock" else "stock_no", kg=kg_due)
            self._goto(session, "main", out)
            self._anything_else(session, out)
        elif intent == "queue":
            info = queue.people_ahead_now(self.db, shop)
            if info.ahead:
                out.say("queue", ahead=info.ahead, minutes=info.minutes)
            else:
                out.say("queue_empty")
            quiet = queue.quietest_tomorrow(self.db, shop)
            if quiet:
                out.say("quietest", time=fmt_time(quiet))
            # At most one advice sentence: the quietest bookable window above (F43).
            self._goto(session, "main", out)
            self._anything_else(session, out)
        elif intent == "book":
            if u is None:  # keypad: first free window tomorrow, any session
                self._plan_booking(session, "tomorrow", None, out)
            elif u.day or u.session:
                self._plan_booking(session, u.day, u.session, out)
            elif queue.paused(shop):
                self._plan_booking(session, "tomorrow", None, out)
            else:
                out.say("ask_book_when")
                self._goto(session, "book_when", out)
        elif intent == "complaint":
            kg = None
            if u is not None:
                kg = u.kilos if u.kilos is not None else (u.numbers[0] if u.numbers else None)
            if kg is None:
                out.say("ask_kg")
                self._goto(session, "ask_kg", out)
            else:
                self._complaint_amount(session, kg, out)
        elif intent == "end":
            out.say("goodbye")
            self._goto(session, "ended", out)

    def _level0(
        self,
        session: DialogueSession,
        intent: str,
        out: _Out,
        shop: Shop | None = None,
        asked: tuple[str | None, str | None] | None = None,
    ) -> None:
        """Level 0 shop: no dealer source and no bookings. Say what is known, with its
        source and age, or say that nothing recent is known; then the best time to go."""
        shop = shop or self._card(session).shop
        state = shopstate.view(self.db, shop)
        before = len(out.parts)
        if intent == "book":
            out.say("no_booking_level0")
            out.actions.append({"type": "booking_refused", "reason": "level0"})
        elif intent == "stock" and (
            state.stock or state.machine or (state.public is not None and state.public.available)
        ):
            if state.machine and state.machine.source == "reports" and state.machine_down:
                self._say_signal(state.machine, out)
            if state.stock and state.stock.source == "reports":
                self._say_signal(state.stock, out)
            self._say_public(state, out)
        elif intent == "queue" and state.queue_ahead is not None:
            out.say(
                "queue_reported",
                ahead=state.queue_ahead,
                minutes=state.wait_minutes(shop.families_per_hour),
            )
        else:
            out.say("no_recent_reports")
        said_status = intent == "stock" and any(
            k != "no_recent_reports" for k, _ in out.parts[before:]
        )
        if not said_status:
            self._best_time(shop, out, *(asked or (None, None)))
        self._goto(session, "main", out)
        if shop.id == self._card(session).shop_id:
            self._anything_else(session, out)
        else:
            out.say("anything_else")

    def _say_public(self, state: shopstate.ShopView, out: _Out) -> None:
        public = state.public
        if public is None or not public.available:
            return
        if public.first_sale is None:
            out.say("public_not_started")
            return
        first = to_ist(public.first_sale)
        if not (public.closed_now and public.opens_at is not None):
            out.say("public_started", when=SpokenTime("at", first.hour, minute=first.minute))
        if public.closed_now and public.opens_at is not None:
            opens = to_ist(public.opens_at)
            out.say(
                "public_closed",
                total=public.total_today,
                opens=SpokenTime("at_hour", opens.hour, minute=opens.minute),
            )
        elif public.possibly_stopped:
            out.say("public_stopped", minutes=public.stopped_minutes)
        out.actions.append(
            {
                "type": "public_pds",
                "first_sale": to_ist(public.first_sale).strftime("%H:%M"),
                "sales_last_hour": public.sales_last_hour,
            }
        )

    def _say_signal(self, signal: shopstate.Signal, out: _Out) -> None:
        what = Part(f"report_part_{_PART[(signal.kind, signal.value)]}")
        if signal.source == "reports" and signal.earlier is not None:
            # Demo reports at a closed shop: when, in words, not "in the last 30 minutes".
            when = SpokenTime("earlier", signal.earlier[1], day=signal.earlier[0])
            if signal.count >= 2:
                out.say("status_from_reports_earlier", what=what, count=signal.count, when=when)
            else:
                out.say("status_one_report_earlier", what=what, when=when)
            return
        if signal.source == "reports":
            if signal.count >= 2:
                out.say(
                    "status_from_reports",
                    what=what,
                    count=signal.count,
                    minutes=crowd.rounded_minutes(float(signal.detail.get("oldest", 0))),
                )
            else:
                out.say(
                    "status_one_report",
                    what=what,
                    minutes=crowd.rounded_minutes(float(signal.age_minutes or 0)),
                )
        else:
            out.say(
                "status_from_reports",
                what=what,
                count=signal.count,
                minutes=crowd.rounded_minutes(float(signal.age_minutes or 0)),
            )

    # --- cardholder reports and check-ins (F31) -------------------------------

    def _reporter(self, session: DialogueSession) -> str:
        return crowd.reporter_hash(
            session.phone_e164 or f"session:{session.id}", self.reporter_salt
        )

    def _report(self, session: DialogueSession, u: Understanding, out: _Out) -> None:
        items: list[list[object]] = []
        for intent, kind in REPORT_INTENTS.items():
            if intent not in u.scores:
                continue
            if kind == "queue_size":
                if not u.numbers:
                    continue
                items.append([kind, int(u.numbers[-1])])
            else:
                items.append([kind, None])
        if not items:
            self._intent(session, "queue", u, out)
            return
        session.data = {**session.data, "pending_reports": items}
        if session.data.get("at_shop"):
            self._read_back_reports(session, out)
        else:
            out.say("ask_at_shop")
            self._goto(session, "confirm_at_shop", out)

    def _read_back_reports(self, session: DialogueSession, out: _Out) -> None:
        parts: list[Part] = []
        for kind, value in session.data.get("pending_reports", []):
            if kind == "queue_size":
                parts.append(Part("report_part_queue", (("count", value),)))
            else:
                parts.append(Part(f"report_part_{kind}"))
        out.say("report_readback", items=parts)
        self._goto(session, "confirm_report", out)

    def _in_confirm_at_shop(self, session: DialogueSession, u: Understanding, out: _Out) -> bool:
        if u.yes:
            session.data = {**session.data, "at_shop": True}
            self._read_back_reports(session, out)
            return True
        if u.no:
            out.say("report_only_at_shop")
            session.data = {**session.data, "pending_reports": []}
            self._goto(session, "main", out)
            return True
        return False

    def _in_confirm_report(self, session: DialogueSession, u: Understanding, out: _Out) -> bool:
        if u.yes:
            shop = self._card(session).shop
            reporter = self._reporter(session)
            saved = []
            for kind, value in session.data.get("pending_reports", []):
                crowd.save(self.db, shop, kind, reporter, "caller", value)
                saved.append(kind)
            if "stock_in" in saved and incentives.crowd_confirmed_today(self.db, shop):
                incentives.stock_arrived(self.db, shop, self.send, "reports")
            session.data = {**session.data, "pending_reports": []}
            out.say("report_saved")
            out.actions.append({"type": "report_saved", "kinds": saved})
            out.say("anything_else")
            self._goto(session, "main", out)
            return True
        if u.no:
            session.data = {**session.data, "pending_reports": []}
            out.say("how_help")
            self._goto(session, "main", out)
            return True
        if u.intent in REPORT_INTENTS:
            self._report(session, u, out)
            return True
        return False

    def _checkin(self, session: DialogueSession, out: _Out) -> None:
        shop = self._card(session).shop
        before = crowd.checkins_recent(self.db, shop)
        crowd.save(self.db, shop, "checkin", self._reporter(session), "caller")
        session.data = {**session.data, "at_shop": True}
        out.say("checkin_saved", count=before + 1)
        out.actions.append({"type": "checkin", "count": before + 1})
        out.say("anything_else")
        self._goto(session, "main", out)

    # --- dealer phone line (F37) ----------------------------------------------------

    def _dealer_update(self, session: DialogueSession, intent: str, out: _Out) -> None:
        shop = self.db.get_one(Shop, int(session.data["dealer_shop"]))
        label = incentives.apply_dealer_update(
            self.db, shop, intent, session.phone_e164 or "", self.reporter_salt, self.send
        )
        session.failures = 0
        out.say("dealer_updated", status=label)
        out.actions.append({"type": "dealer_update", "shop": shop.code, "intent": intent})
        out.say("dealer_again")
        self._goto(session, "dealer_menu", out)

    def _in_dealer_menu(self, session: DialogueSession, u: Understanding, out: _Out) -> bool:
        pack = get_pack(session.state_pack)
        intent = dealer_intent(" ".join(u.tokens), pack, DEALER_STATUS_INTENTS)
        if intent is None and u.numbers and str(u.numbers[0]) in incentives.DEALER_KEYS:
            intent = incentives.DEALER_KEYS[str(u.numbers[0])]
        if intent is not None:
            # Spoken updates are read back and saved after a yes; keys stay one press (F54).
            session.data = {**session.data, "dealer_pending": intent}
            out.say("dealer_confirm", status=incentives.DEALER_LABELS[intent])
            self._goto(session, "dealer_confirm", out)
            return True
        if u.intent == "end" or u.no:
            out.say("goodbye")
            self._goto(session, "ended", out)
            return True
        return False

    def _in_dealer_confirm(self, session: DialogueSession, u: Understanding, out: _Out) -> bool:
        intent = session.data.get("dealer_pending")
        session.data = {k: v for k, v in session.data.items() if k != "dealer_pending"}
        if u.yes and not u.no and intent:
            self._dealer_update(session, str(intent), out)
            return True
        if u.no:
            out.say("dealer_not_saved")
            out.say("dealer_again")
            self._goto(session, "dealer_menu", out)
            return True
        self._goto(session, "dealer_menu", out)
        return self._in_dealer_menu(session, u, out)

    # --- nearby shops (F34) -------------------------------------------------------

    def _booking_shop(self, session: DialogueSession) -> Shop:
        """The card's own shop, or the nearby shop the caller chose."""
        other = session.data.get("shop_override")
        if other:
            return self.db.get_one(Shop, int(other))
        return self._card(session).shop

    def _anything_else(self, session: DialogueSession, out: _Out) -> None:
        """Close an answer: offer a nearby shop when this one needs an alternative
        (out of stock, machine down, long wait, upheld complaints), else "anything else?"."""
        shop = self._card(session).shop
        if not session.data.get("nearby_done") and not session.data.get("shop_override"):
            needed = nearby.needs_alternative(self.db, shop)
            found = nearby.candidates(self.db, shop) if needed else []
            if found:
                session.data = {
                    **session.data,
                    "nearby": [c.shop.id for c in found],
                    "nearby_index": 0,
                }
                self._offer_nearby(session, found[0], out)
                return
        out.say("anything_else")

    def _offer_nearby(self, session: DialogueSession, c: nearby.Candidate, out: _Out) -> None:
        values = {
            "code": c.shop.code,
            "landmark": c.landmark or c.shop.area,
            "km": f"{c.km:.1f}",
            "minutes": max(1, c.wait),
        }
        if incentives.fair_shop(self.db, c.shop):
            out.say("fair_shop_note")
        # One sentence that ends in the question ("…; want to go there?"), F43.
        if c.open_now:
            out.say("nearby_offer" if c.confirmed_ok else "nearby_offer_plain", **values)
        else:
            # Closed now (F46): when it opens and the usual wait then, never a wait "now".
            opens = SpokenTime("opens", c.opens_hour, day=c.opens_day)
            if c.stock_when is not None:
                when = SpokenTime("earlier", c.stock_when[1], day=c.stock_when[0])
                out.say("nearby_offer_closed_stock", **values, opens=opens, when=when)
            else:
                out.say("nearby_offer_closed", **values, opens=opens)
        queue.log_event(self.db, session.channel, "nearby_offered", f"shop:{c.shop.code}")
        out.actions.append(
            {
                "type": "nearby_offer",
                "shop": c.shop.code,
                "km": round(c.km, 1),
                "wait": c.wait,
                "level": c.level,
            }
        )
        # One stored result per suggestion: the reply after "yes" repeats it (F46).
        plan = {
            "shop": c.shop.code,
            "open": c.open_now,
            "ok": c.confirmed_ok,
            "wait": max(1, c.wait),
            "opens_day": c.opens_day,
            "opens_hour": c.opens_hour,
        }
        session.data = {**session.data, "nearby_wait": max(1, c.wait), "nearby_plan": plan}
        self._goto(session, "nearby_offer", out)

    def _in_nearby_offer(self, session: DialogueSession, u: Understanding, out: _Out) -> bool:
        ids = list(session.data.get("nearby", []))
        index = int(session.data.get("nearby_index", 0))
        accepted = u.yes or u.intent == "nearby_yes" or "nearby_yes" in u.scores
        if accepted and not u.no and index < len(ids):
            target = self.db.get_one(Shop, ids[index])
            session.data = {**session.data, "shop_override": target.id, "nearby_done": True}
            out.say("nearby_accepted", code=target.code)
            out.actions.append({"type": "nearby_accepted", "shop": target.code})
            queue.log_event(self.db, session.channel, "nearby_accepted", f"shop:{target.code}")
            self._nearby_when(session, target, out)
            if levels.takes_bookings(self.db, target):
                out.say("ask_book_when")
                self._goto(session, "book_when", out)
            else:
                out.say("anything_else")
                self._goto(session, "main", out)
            return True
        if u.no:
            index += 1
            session.data = {**session.data, "nearby_index": index}
            shop = self._card(session).shop
            found = [c for c in nearby.candidates(self.db, shop) if c.shop.id in ids[index:]]
            if found:
                self._offer_nearby(session, found[0], out)
            else:
                session.data = {**session.data, "nearby_done": True}
                out.say("anything_else")
                self._goto(session, "main", out)
            return True
        if u.intent:
            session.data = {**session.data, "nearby_done": True}
            self._goto(session, "main", out)
            return self._in_main(session, u, out)
        return False

    def _nearby_when(self, session: DialogueSession, target: Shop, out: _Out) -> None:
        """F44: go now with the quoted wait if the shop is open, in stock and working;
        else today's best remaining time, else tomorrow's (best_time picks the day)."""
        plan = dict(session.data.get("nearby_plan") or {})
        if plan.get("shop") != target.code:
            plan = {}
        if plan and not plan.get("open"):
            # Closed when offered: repeat the same opening time and wait (F46).
            minutes = int(plan["wait"])
            opens = SpokenTime("opens", int(plan["opens_hour"]), day=str(plan["opens_day"]))
            out.say("nearby_closed_when", opens=opens, minutes=minutes)
            out.actions.append(
                {
                    "type": "nearby_opens",
                    "shop": target.code,
                    "wait": minutes,
                    "day": plan["opens_day"],
                }
            )
            return
        now = now_utc()
        if plan:
            ok = bool(plan.get("ok"))
        else:
            ok = nearby.status_ok(self.db, target, now)[0] and publicpds.is_open(target, now)
        if ok:
            minutes = int(plan.get("wait") or nearby.predicted_wait(self.db, target))
            out.say("nearby_go_now", minutes=max(1, minutes))
            out.actions.append({"type": "nearby_go_now", "shop": target.code, "wait": minutes})
        else:
            self._best_time(target, out)

    def _best_time(
        self, shop: Shop, out: _Out, day_word: str | None = None, part: str | None = None
    ) -> None:
        if day_word not in (None, "today", "tomorrow"):
            day_word = None  # an ISO date carried in a booking offer
        advice = besttime.best_time(self.db, shop, day_word=day_word, part=part)
        if advice is None:
            return
        day = self._day_label(advice.day)
        when = SpokenTime("advice", advice.hour, besttime.session_starts(shop))
        if advice.busy_part is not None:
            key = "best_time_part_busy" if advice.known else "best_time_part_busy_usual"
            out.say(key, day=day, part=Word(advice.busy_part), when=when, minutes=advice.minutes)
        elif advice.known:
            out.say("best_time_known", day=day, when=when, minutes=advice.minutes)
        else:
            out.say("best_time_usual", day=day, when=when)
        out.actions.append(
            {
                "type": "best_time_advice",
                "time": advice.time,
                "day": advice.day.isoformat(),
                "known": advice.known,
            }
        )

    def _plan_booking(
        self, session: DialogueSession, day_word: str | None, session_word: str | None, out: _Out
    ) -> None:
        card = self._card(session)
        shop = self._booking_shop(session)
        if not levels.takes_bookings(self.db, shop):
            self._level0(session, "book", out, shop, asked=(day_word, session_word))
            return
        today = ist_today()
        day = (
            today
            if day_word == "today"
            else today + timedelta(days=2 if day_word == "day_after" else 1)
        )
        if isinstance(day_word, str) and len(day_word) == 10:  # ISO date carried in offer
            day = date.fromisoformat(day_word)
        try:
            queue.check_can_book(self.db, card, day, shop)
        except queue.BookingRefused as refused:
            self._refused(session, refused, out)
            return
        windows = queue.offers(self.db, shop, day, session_word)
        if not windows:
            out.say(
                "no_slots",
                day=self._day_label(day),
                session=Word(session_word) if session_word else "",
            )
            self._goto(session, "book_when", out)
            return
        self._offer(session, windows[0], session_word, [], out)

    def _offer(
        self,
        session: DialogueSession,
        window: Window,
        session_word: str | None,
        tried: list[int],
        out: _Out,
    ) -> None:
        session.data = {
            **session.data,
            "offer": {
                "day": window.date.isoformat(),
                "session": session_word,
                "tried": [*tried, window.id],
                "window_id": window.id,
            },
        }
        out.say("book_offer", day=self._day_label(window.date), time=fmt_time(window.start_time))
        self._goto(session, "confirm_booking", out)

    def _confirm_booking(self, session: DialogueSession, offer: dict[str, Any], out: _Out) -> None:
        card = self._card(session)
        window = self.db.get_one(Window, offer["window_id"])
        window_shop = self.db.get_one(Shop, window.shop_id)
        try:
            token = queue.book(self.db, card, window, session.channel)
        except queue.BookingRefused as refused:
            if refused.reason == "full":
                self._plan_booking(session, offer["day"], offer.get("session"), out)
            else:
                self._refused(session, refused, out)
            return
        reminders.schedule(self.db, token)
        via = "WhatsApp" if session.channel == "whatsapp" else "SMS"
        out.say("booked", token=token.label, via=via)
        out.actions.append(
            {
                "type": "booking_created",
                "token": token.label,
                "date": window.date.isoformat(),
                "time": fmt_time(window.start_time),
            }
        )
        if session.phone_e164:
            pack = get_pack(session.state_pack)
            body = pack.phrase(
                "sms_booking",
                session.language,
                date=window.date.strftime("%d %b"),
                time=fmt_time(window.start_time),
                token=token.label,
                last4=card.last4,
                shop=window_shop.code,
            )
            self.send("whatsapp" if via == "WhatsApp" else "sms", session.phone_e164, body)
        self._summary(
            session, f"Token {token.label} {window.date:%d %b} {fmt_time(window.start_time)}"
        )
        out.say("anything_else")
        self._goto(session, "main", out)

    def _refused(self, session: DialogueSession, refused: queue.BookingRefused, out: _Out) -> None:
        if refused.reason == "paused":
            shop = self._booking_shop(session)
            if session.data.get("warned") == _alert_keys(shop) and _alert_keys(shop):
                # Already warned this call: the reason is the answer, in one sentence (F43).
                key = "machine" if shop.status_machine != "working" else "stock"
                out.say(f"booking_paused_{key}")
            else:
                self._status_alerts(shop, out, session, force=True)
                out.say("booking_paused")
        elif refused.reason == "month" and refused.existing is not None:
            existing: Token = refused.existing
            when = existing.window.start_time if existing.window else None
            out.say(
                "booking_refused_month",
                day=self._day_label(existing.date),
                time=fmt_time(when) if when else "",
                token=existing.label,
            )
        out.actions.append({"type": "booking_refused", "reason": refused.reason})
        self._goto(session, "main", out)
        self._anything_else(session, out)

    def _complaint_amount(self, session: DialogueSession, kg: int, out: _Out) -> None:
        card = self._card(session)
        due = queue.entitlement_grams(card) // 1000
        if kg >= due:
            out.say("complaint_none", due=due, kg=kg)
            out.say("anything_else")
            self._goto(session, "main", out)
            return
        session.data = {**session.data, "complaint_kg": kg}
        out.say("complaint_readback", kg=kg)
        self._goto(session, "confirm_kg", out)

    # --- failures, language, ending -----------------------------------------

    def _failure(self, session: DialogueSession, out: _Out) -> None:
        session.failures += 1
        if session.failures == 2 and session.engine == "primary":
            session.engine = "backup"
            out.actions.append({"type": "engine_switched", "engine": "backup"})
        if session.failures >= 3:
            session.used_menu = True
            out.say("menu_text" if session.channel == "whatsapp" else "menu")
            out.actions.append({"type": "menu_shown"})
            self._goto(session, "menu", out)
            return
        out.say("sorry")
        if session.state == "choose_card":
            out.expect = "digits"

    def _switch_language(self, session: DialogueSession, target: str, out: _Out) -> None:
        pack = get_pack(session.state_pack)
        lang = pack.reply_language(target)
        session.language = lang
        out.language = lang
        if session.card_id:
            self._card(session).language = lang
        out.say("language_switched")
        out.actions.append({"type": "language_switched", "language": lang})

    def _end(self, session: DialogueSession, out: _Out, silent: bool = False) -> Reply:
        session.state = "ended"
        session.ended_at = now_utc()
        items = session.data.get("summary", [])
        if items and session.phone_e164 and not session.data.get("summary_sent"):
            pack = get_pack(session.state_pack)
            body = pack.phrase("summary", session.language, items="; ".join(items))
            self.send(
                "whatsapp" if session.channel == "whatsapp" else "sms", session.phone_e164, body
            )
            session.data = {**session.data, "summary_sent": True}
            out.actions.append({"type": "summary_sent"})
        out.actions.append({"type": "call_ended"})
        if silent and not out.parts:
            return self._finish(session, out, ended=True, log=False)
        return self._finish(session, out, ended=True)

    # --- helpers --------------------------------------------------------------

    def _finish(
        self, session: DialogueSession, out: _Out, ended: bool = False, log: bool = True
    ) -> Reply:
        self._explain(session, out)
        text = out.render(session.language)
        if out.menu is None and session.state == "menu":
            out.menu = [{"key": k, "intent": v} for k, v in MENU.items()]
        if out.menu is None and session.state == "dealer_menu":
            out.menu = [{"key": k, "intent": v} for k, v in incentives.DEALER_KEYS.items()]
        expect = out.expect
        if session.state in _YES_NO_STATES:
            expect = "yes_no"
        elif session.state in ("ask_digits", "choose_card"):
            expect = "digits"
        elif session.state in ("menu", "dealer_menu"):
            expect = "menu"
        self._trace(session, out, text)
        if log and text:
            self.db.add(
                Turn(
                    session_id=session.id,
                    role="app",
                    text=text,
                    language=session.language,
                    created_at=now_utc(),
                )
            )
        self.db.flush()
        return Reply(
            session_id=session.id,
            text=text,
            gloss=out.render("en"),
            language=session.language,
            state=session.state,
            ended=ended or session.state == "ended",
            expect=expect,
            actions=out.actions,
            menu=out.menu,
            engine=session.engine,
            understood=out.understood,
        )

    def _trace(self, session: DialogueSession, out: _Out, text: str) -> None:
        """Save one caller turn for the "How it decides" page (F53), digits masked."""
        if out.understood is None and out.keypad is None:
            return
        info = dict(out.understood or {})
        if out.keypad is not None:
            info = {"transcript": f"[keypad {out.keypad}]", "intent": None, "engine": "keypad",
                    "source": "keypad", "rule": "Keypad: the menu key or digits decide, "
                    "the same flow as speech"}  # fmt: skip
        # Callers say card tails ("0421"), replies read them back: mask both (F53).
        info["transcript"] = _TRACE_DIGITS.sub(
            "[number]", llm.mask(str(info.get("transcript", "")))
        )
        slots = dict(info.get("slots") or {})
        if slots.get("numbers"):
            slots["numbers"] = [n if n < 100 else "[number]" for n in slots["numbers"]]
        info["slots"] = slots
        info["reply"] = _REPLY_DIGITS.sub("[number]", llm.mask(text))
        info["actions"] = [a.get("type") for a in out.actions if a.get("type")]
        info["state"] = session.state
        info["ms"] = round((time.perf_counter() - out.started) * 1000, 1)
        self.db.add(DecisionTrace(session_id=session.id, data=info, created_at=now_utc()))

    def _goto(self, session: DialogueSession, state: str, out: _Out) -> None:
        session.state = state

    def _log_caller(
        self, session: DialogueSession, text: str, event: Event, understood: bool
    ) -> None:
        self.db.add(
            Turn(
                session_id=session.id,
                role="caller",
                text=text,
                language=event.language or "",
                engine=event.engine,
                confidence=event.confidence,
                understood=understood,
                created_at=now_utc(),
            )
        )

    def _summary(self, session: DialogueSession, item: str) -> None:
        session.data = {**session.data, "summary": [*session.data.get("summary", []), item]}

    def _linked_cards(self, phone: str | None) -> list[Card]:
        if not phone:
            return []
        links = self.db.scalars(
            select(PhoneLink).where(PhoneLink.phone_e164 == phone).order_by(PhoneLink.id)
        )
        return [link.card for link in links]

    def _card_by_digits(self, digits: str) -> Card | None:
        for card in self.db.scalars(select(Card)):
            if card.digits == digits:
                return card
        return None

    def _set_card(self, session: DialogueSession, card: Card, out: _Out) -> None:
        fresh = list(session.data.get("demo_fresh", []))
        if self.demo_mode and card.id not in fresh:
            # Shared live demo: a demo card starts fresh in every new session (F23).
            demo.refresh_card(self.db, card)
            session.data = {**session.data, "demo_fresh": [*fresh, card.id]}
        session.card_id = card.id
        session.state_pack = card.state_pack
        pack = get_pack(card.state_pack)
        session.language = pack.reply_language(card.language)
        out.pack, out.language = pack, session.language

    def _card(self, session: DialogueSession) -> Card:
        if session.card_id is None:
            raise RuntimeError("no card on this session yet")
        return self.db.get_one(Card, session.card_id)

    def _status_alerts(
        self, shop: Shop, out: _Out, session: DialogueSession | None = None, force: bool = False
    ) -> None:
        """Stock/machine warnings: once per call, again only if the status changed (F43)."""
        if session is not None:
            keys = _alert_keys(shop) if levels.takes_bookings(self.db, shop) else None
            if keys is not None:
                if not force and session.data.get("warned") == keys:
                    return
                session.data = {**session.data, "warned": keys}
        if not levels.takes_bookings(self.db, shop):
            # Level 0: no dealer status; say confirmed problems from reports, with source.
            state = shopstate.view(self.db, shop)
            if state.stock_out and state.stock:
                self._say_signal(state.stock, out)
            if state.machine_down and state.machine:
                self._say_signal(state.machine, out)
            return
        if shop.status_stock != "in_stock":
            out.say("status_stock_out")
        if shop.status_machine != "working":
            out.say("status_machine_down")

    def _day_label(self, day: date) -> Word | str:
        today = ist_today()
        if day == today:
            return Word("today")
        if day == today + timedelta(days=1):
            return Word("tomorrow")
        return day.strftime("%d %b")


def _code_hash(code: str, salt: int) -> str:
    return hashlib.sha256(f"{salt}:{code}".encode()).hexdigest()


def _alert_keys(shop: Shop) -> list[str]:
    keys = []
    if shop.status_stock != "in_stock":
        keys.append("stock_out")
    if shop.status_machine != "working":
        keys.append("machine_down")
    return keys


_PART = {
    ("stock", "in_stock"): "stock_in",
    ("stock", "out"): "stock_out",
    ("machine", "down"): "machine_down",
    ("machine", "working"): "machine_ok",
}

_YES_NO_STATES = {
    "dealer_confirm",
    "helpline_offer",
    "confirm_reference",
    "nearby_offer",
    "confirm_at_shop",
    "confirm_report",
    "confirm_card",
    "confirm_digits",
    "confirm_booking",
    "confirm_kg",
}


def _card_labels(cards: list[Card]) -> list[str]:
    """Last 4 digits, or last 6 when two cards share their last 4."""
    last4 = [c.last4 for c in cards]
    return [c.digits[-6:] if last4.count(c.last4) > 1 else c.last4 for c in cards]
