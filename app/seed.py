"""Demo data for the Hyderabad pilot (Shop 108, Malakpet). Everything here is fictional."""

from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app import demohours
from app.clock import ist_to_utc, ist_today, now_utc
from app.crowd import reporter_hash
from app.models import (
    BroadcastOptin,
    Card,
    CardHolder,
    Complaint,
    DecisionTrace,
    DemoCard,
    DialogueSession,
    Distribution,
    Event,
    Grievance,
    HourlyProfile,
    Outbox,
    PhoneLink,
    PublicSale,
    Reminder,
    Report,
    ReporterScore,
    Shop,
    ShopProfile,
    StatusTimer,
    Token,
    Turn,
    Volunteer,
    Window,
)
from app.slots import build_windows

# Salt used for demo hashes; must equal Settings.reporter_salt's default.
DEMO_REPORTER_SALT = "ration-bolo-reporter-salt"

SHOP_CODE = "108"


def _evening_close() -> str:
    """Kept for callers and tests: the evening closing time (see app.demohours)."""
    return demohours.sessions()[-1][1] if demohours.mode() == demohours.STANDARD else "20:00"


PILOT_SESSIONS = demohours.sessions()  # DEMO_HOURS / DEMO_EVENING_CLOSE (F48)
KG_PER_PERSON_RICE = 6

DEMO_CALLERS = {
    "lakshmi": {"phone": "+919000004401", "label": "Lakshmi (Telugu, card 0421)"},
    "salma": {"phone": "+919000007702", "label": "Salma (Hindi, card 0513)"},
    "family": {"phone": "+919000009903", "label": "Family phone (2 cards)"},
    "meena": {"phone": "+919000006603", "label": "Meena (Tamil, draft Tamil Nadu pack)"},
    "ramu": {"phone": "+919000008804", "label": "Ramu (Telugu, Shop 112 · Level 0)"},
    "ravi": {"phone": "+919000005505", "label": "Ravi (English, card 0644)"},
    "imran": {"phone": "+919000003306", "label": "Imran (Hindi, Shop 112 · Level 0)"},
    "dealer108": {"phone": "+919000001080", "label": "Dealer of Shop 108 (dealer phone line)"},
    "unknown": {"phone": "+919000000000", "label": "Unknown number"},
}

# Delete order respects foreign keys.
_ALL_TABLES = [
    Volunteer,
    BroadcastOptin,
    Grievance,
    HourlyProfile,
    PublicSale,
    Report,
    ReporterScore,
    StatusTimer,
    ShopProfile,
    DecisionTrace,
    Turn,
    DialogueSession,
    Reminder,
    Distribution,
    Complaint,
    Token,
    Window,
    PhoneLink,
    CardHolder,
    DemoCard,
    Outbox,
    Event,
    Card,
    Shop,
]


def is_empty(db: Session) -> bool:
    return (db.scalar(select(func.count()).select_from(Shop)) or 0) == 0


def ensure_windows(db: Session, shop: Shop, day: date) -> list[Window]:
    """Windows are generated per day, on first use."""
    existing = list(
        db.scalars(
            select(Window)
            .where(Window.shop_id == shop.id, Window.date == day)
            .order_by(Window.start_time)
        )
    )
    if existing:
        return existing
    for spec in build_windows(shop.sessions, shop.families_per_hour, shop.booked_share):
        db.add(
            Window(
                shop_id=shop.id,
                date=day,
                start_time=spec.start,
                booked_capacity=spec.booked_capacity,
                walkin_capacity=spec.walkin_capacity,
            )
        )
    db.flush()
    return ensure_windows(db, shop, day)


def seed_demo(db: Session, now: datetime | None = None) -> None:
    now = now or now_utc()
    today = ist_today(now)
    tomorrow = today + timedelta(days=1)
    rng = random.Random(108)

    shop = Shop(
        code=SHOP_CODE,
        name="Fair Price Shop 108",
        area="Malakpet, Hyderabad",
        state_pack="telangana",
        sessions=demohours.sessions(),
        families_per_hour=30,
        booked_share=0.5,
        status_stock="in_stock",
        status_machine="working",
    )
    db.add(shop)
    db.flush()

    def card(no: str, members: int, lang: str, name: str) -> Card:
        c = Card(
            card_no=no, shop_id=shop.id, members=members, language=lang, state_pack="telangana"
        )
        db.add(c)
        db.flush()
        db.add(CardHolder(card_id=c.id, display_name=name))
        db.add(DemoCard(card_id=c.id, language=lang))
        return c

    lakshmi = card("TS-108-0421", 4, "te", "Lakshmi (demo)")
    salma = card("TS-108-0513", 3, "hi", "Salma (demo)")
    fam_a = card("TS-108-0610", 5, "te", "Family card A (demo)")
    fam_b = card("TS-108-0733", 2, "te", "Family card B (demo)")
    for c, phone in [
        (lakshmi, DEMO_CALLERS["lakshmi"]["phone"]),
        (salma, DEMO_CALLERS["salma"]["phone"]),
        (fam_a, DEMO_CALLERS["family"]["phone"]),
        (fam_b, DEMO_CALLERS["family"]["phone"]),
    ]:
        db.add(PhoneLink(phone_e164=phone, card_id=c.id, source="seed"))

    others = [
        card(
            f"TS-108-{1000 + i}",
            rng.randint(1, 6),
            rng.choice(["te", "te", "hi"]),
            f"Demo family {i}",
        )
        for i in range(1, 71)
    ]

    # Today: 18 walk-ins waiting.
    for n, c in enumerate(others[:18], start=1):
        issued = ist_to_utc(today, time(8, 0)) + timedelta(minutes=4 * n)
        db.add(
            Token(
                shop_id=shop.id,
                date=today,
                token_no=n,
                kind="walkin",
                card_id=c.id,
                status="waiting",
                issued_at=min(issued, now),
                channel="dealer",
            )
        )

    # Tomorrow: morning windows 08:00 to 10:00 fully booked → first free is 10:20.
    windows = ensure_windows(db, shop, tomorrow)
    booked_cards = iter(others[18:])
    token_no = 0
    for w in windows:
        if w.start_time > time(10, 0):
            break
        for _ in range(w.booked_capacity):
            token_no += 1
            db.add(
                Token(
                    shop_id=shop.id,
                    date=tomorrow,
                    token_no=token_no,
                    kind="booked",
                    card_id=next(booked_cards).id,
                    window_id=w.id,
                    status="booked",
                    issued_at=now - timedelta(hours=rng.randint(1, 30)),
                    channel="call",
                )
            )

    _seed_history(db, shop, others, today, rng)
    _seed_tamil_nadu(db)
    _seed_v3_shops(db, shop)
    _demo_caller(db, shop, "TS-108-0644", 3, "en", "Ravi (demo)", "ravi")
    _seed_hourly_history(db, rng)
    db.add(Event(at=now, actor="system", action="demo_seeded", object=f"shop:{shop.code}"))
    db.commit()


def _seed_history(
    db: Session, shop: Shop, cards: list[Card], today: date, rng: random.Random
) -> None:
    """A week of past activity so the metrics page looks real."""
    engines = ["wispr"] * 7 + ["sarvam"] * 2 + ["browser"]
    for back in range(7, 0, -1):
        day = today - timedelta(days=back)
        for n in range(1, 13):
            c = rng.choice(cards)
            kind = "booked" if n % 2 else "walkin"
            slot_start = ist_to_utc(day, time(8, 0)) + timedelta(minutes=20 * (n // 2))
            wait = rng.randint(4, 18) if kind == "booked" else rng.randint(25, 95)
            issued = slot_start if kind == "booked" else slot_start - timedelta(minutes=wait - 5)
            served = issued + timedelta(minutes=wait)
            tok = Token(
                shop_id=shop.id,
                date=day,
                token_no=n,
                kind=kind,
                card_id=c.id,
                status="served",
                issued_at=issued,
                arrived_at=issued,
                served_at=served,
                channel=rng.choice(["call", "whatsapp", "dealer"]),
            )
            db.add(tok)
            db.flush()
            grams = c.members * KG_PER_PERSON_RICE * 1000
            db.add(
                Distribution(
                    card_id=c.id,
                    shop_id=shop.id,
                    grams_given=grams,
                    served_at=served,
                    token_id=tok.id,
                )
            )
            db.add(
                Event(
                    at=served,
                    actor="dealer",
                    action="served",
                    object=f"token:{tok.id}",
                    detail={"kind": kind, "wait_minutes": wait},
                )
            )
        for _ in range(rng.randint(5, 9)):
            c = rng.choice(cards)
            started = ist_to_utc(day, time(rng.randint(7, 19), rng.randint(0, 59)))
            menu = rng.random() < 0.12
            heard_by = rng.choice(engines)
            sess = DialogueSession(
                channel=rng.choice(["call", "call", "whatsapp"]),
                phone_masked="+91 •••• ••" + str(rng.randint(1000, 9999)),
                card_id=c.id,
                language=c.language,
                state="ended",
                used_menu=menu,
                engine="backup" if heard_by == "sarvam" else "primary",
                started_at=started,
                last_activity_at=started,
                ended_at=started + timedelta(minutes=2),
            )
            db.add(sess)
            db.flush()
            for t in range(rng.randint(2, 4)):
                db.add(
                    Turn(
                        session_id=sess.id,
                        role="caller",
                        text="(demo transcript)",
                        language=c.language,
                        engine=heard_by,
                        understood=not (menu and t == 0),
                        created_at=started + timedelta(seconds=20 * t),
                    )
                )
            db.add(
                Event(
                    at=started,
                    actor=sess.channel,
                    action="intent",
                    object=f"session:{sess.id}",
                    detail={"intent": rng.choice(["stock", "queue", "book"])},
                )
            )
    c1, c2 = cards[60], cards[61]
    db.add(
        Complaint(
            complaint_no="C-108-0001",
            card_id=c1.id,
            shop_id=shop.id,
            grams_due=c1.members * 6000,
            grams_received=c1.members * 6000 - 4000,
            status="resolved",
            outcome="Dealer gave the missing 4 kg on recheck",
            created_at=ist_to_utc(today - timedelta(days=6), time(10, 0)),
            resolved_at=ist_to_utc(today - timedelta(days=3), time(12, 0)),
        )
    )
    db.add(
        Complaint(
            complaint_no="C-108-0002",
            card_id=c2.id,
            shop_id=shop.id,
            grams_due=c2.members * 6000,
            grams_received=c2.members * 6000 - 3000,
            status="open",
            created_at=ist_to_utc(today - timedelta(days=2), time(17, 0)),
        )
    )


def _seed_tamil_nadu(db: Session) -> None:
    """A second, draft state pack's shop: proves a new state is a file plus data."""
    shop = Shop(
        code="201",
        name="Fair Price Shop 201",
        area="Tambaram, Chennai (draft pack)",
        state_pack="tamil_nadu",
        sessions=demohours.sessions(),
        families_per_hour=30,
        booked_share=0.5,
        status_stock="in_stock",
        status_machine="working",
    )
    db.add(shop)
    db.flush()
    meena = Card(
        card_no="TN-201-0618", shop_id=shop.id, members=3, language="ta", state_pack="tamil_nadu"
    )
    db.add(meena)
    db.flush()
    db.add(CardHolder(card_id=meena.id, display_name="Meena (demo)"))
    db.add(DemoCard(card_id=meena.id, language="ta"))
    db.add(PhoneLink(phone_e164=DEMO_CALLERS["meena"]["phone"], card_id=meena.id, source="seed"))


# Version 3 demo shops near Malakpet (coordinates are approximate and fictional).
V3_SHOPS = [
    # code, name, area, level, lat, lon, ward, landmark
    (
        "112",
        "Fair Price Shop 112",
        "Saidabad, Hyderabad",
        0,
        17.3644,
        78.4983,
        "Saidabad",
        "near Saidabad bus stop",
    ),
    (
        "115",
        "Fair Price Shop 115",
        "Moosarambagh, Hyderabad",
        1,
        17.3752,
        78.5153,
        "Moosarambagh",
        "near Moosarambagh bridge",
    ),
    (
        "109",
        "Fair Price Shop 109",
        "Chanchalguda, Hyderabad",
        0,
        17.3800,
        78.4850,
        "Chanchalguda",
        "near Chanchalguda junction",
    ),
]


def _seed_v3_shops(db: Session, shop108: Shop) -> None:
    """Version 3: Shop 108 is Level 2; nearby Level 0 and Level 1 shops; caller Ramu."""
    db.add(
        ShopProfile(
            shop_id=shop108.id,
            level=2,
            lat=17.3752,
            lon=78.4983,
            ward="Malakpet",
            landmark="near Malakpet railway station",
            portability=True,
            dealer_phone_hash=reporter_hash(DEMO_CALLERS["dealer108"]["phone"], DEMO_REPORTER_SALT),
        )
    )
    # Two opted-in cardholders for the "Rice arrived" broadcast (fictional phones).
    for n, (card_no, phone, channel) in enumerate(
        (("TS-108-1065", "+919000001165", "call"), ("TS-108-1066", "+919000001166", "whatsapp"))
    ):
        card = db.scalars(select(Card).where(Card.card_no == card_no)).one()
        db.add(PhoneLink(phone_e164=phone, card_id=card.id, source="seed"))
        db.add(
            BroadcastOptin(
                card_id=card.id,
                shop_id=shop108.id,
                channel=channel,
                opted_in_at=now_utc() - timedelta(days=3 + n),
            )
        )
    for code, name, area, level, lat, lon, ward, landmark in V3_SHOPS:
        shop = Shop(
            code=code,
            name=name,
            area=area,
            state_pack="telangana",
            sessions=demohours.sessions(),
            families_per_hour=30,
            booked_share=0.5,
            status_stock="in_stock",
            status_machine="working",
        )
        db.add(shop)
        db.flush()
        db.add(
            ShopProfile(
                shop_id=shop.id,
                level=level,
                lat=lat,
                lon=lon,
                ward=ward,
                landmark=landmark,
                portability=True,
            )
        )
        if code == "112":
            ramu = Card(
                card_no="TS-112-0207",
                shop_id=shop.id,
                members=5,
                language="te",
                state_pack="telangana",
            )
            db.add(ramu)
            db.flush()
            db.add(CardHolder(card_id=ramu.id, display_name="Ramu (demo)"))
            db.add(DemoCard(card_id=ramu.id, language="te"))
            db.add(
                PhoneLink(phone_e164=DEMO_CALLERS["ramu"]["phone"], card_id=ramu.id, source="seed")
            )
        if code == "112":
            _demo_caller(db, shop, "TS-112-0311", 4, "hi", "Imran (demo)", "imran")
        if code == "112":
            _seed_112_reports(db, shop)
        if code == "109":
            _seed_109_complaints(db, shop)
            # An SHG volunteer runs tokens today (Level 1 · volunteer) with 15 waiting.
            db.add(
                Volunteer(
                    shop_id=shop.id,
                    display_label="SHG volunteer (demo)",
                    starts_on=ist_today() - timedelta(days=7),
                    ends_on=ist_today() + timedelta(days=30),
                    on_duty=True,
                )
            )
            for n in range(1, 16):
                db.add(
                    Token(
                        shop_id=shop.id,
                        date=ist_today(),
                        token_no=n,
                        kind="walkin",
                        status="waiting",
                        channel="volunteer",
                        issued_at=ist_to_utc(ist_today(), time(8, 0)) + timedelta(minutes=4 * n),
                    )
                )
        if code == "115":  # Level 1: 12 walk-ins waiting today (about 24 minutes)
            for n in range(1, 13):
                db.add(
                    Token(
                        shop_id=shop.id,
                        date=ist_today(),
                        token_no=n,
                        kind="walkin",
                        status="waiting",
                        channel="dealer",
                        issued_at=ist_to_utc(ist_today(), time(8, 0)) + timedelta(minutes=5 * n),
                    )
                )
        for i in range(1, 9):
            card = Card(
                card_no=f"TS-{code}-{3000 + i}",
                shop_id=shop.id,
                members=1 + i % 5,
                language="te" if i % 3 else "hi",
                state_pack="telangana",
            )
            db.add(card)
            db.flush()
            db.add(CardHolder(card_id=card.id, display_name=f"Demo family {code}-{i}"))
            db.add(DemoCard(card_id=card.id, language=card.language))


def _seed_109_complaints(db: Session, shop: Shop) -> None:
    """Six short-ration complaints at Shop 109 this month (4 upheld within 7 days, 1 later,
    1 open), on fictional cards: shows the transparency page and the nearby-shop rule."""
    now = now_utc()
    day = ist_today().day
    for i in range(6):
        card = Card(
            card_no=f"TS-109-{4000 + i}",
            shop_id=shop.id,
            members=4,
            language="te",
            state_pack="telangana",
        )
        db.add(card)
        db.flush()
        db.add(DemoCard(card_id=card.id, language="te"))
        back = 10 if i == 4 else i + 1  # the fifth one was resolved late (after 8 days)
        created = now - timedelta(days=min(back, max(day - 1, 0)), hours=6)
        resolved = None
        if i < 4:
            resolved = min(now, created + timedelta(hours=30))
        elif i == 4 and created + timedelta(days=8) <= now:
            resolved = created + timedelta(days=8)
        db.add(
            Complaint(
                complaint_no=f"C-109-{i + 1:04d}",
                card_id=card.id,
                shop_id=shop.id,
                grams_due=24000,
                grams_received=24000 - 3000 * (1 + i % 3),
                status="resolved" if resolved else "open",
                outcome="Missing rice given on recheck" if resolved else None,
                created_at=created,
                resolved_at=resolved,
            )
        )


def _seed_112_reports(db: Session, shop: Shop) -> None:
    """Shop 112 (Level 0): rice confirmed by 4 cardholder reports in the last 30 minutes
    and two queue reports of 4 people. Reporter hashes start with "demo-" so demo mode
    keeps them fresh (see app.demo.refresh_demo_reports)."""
    now = now_utc()
    for n, minutes in enumerate((28, 19, 11, 4), start=1):
        db.add(
            Report(
                shop_id=shop.id,
                kind="stock_in",
                reporter_hash=f"demo-112-r{n}",
                source="caller",
                weight=1.0,
                scored=True,
                created_at=now - timedelta(minutes=minutes),
            )
        )
    for n, minutes in ((5, 12), (6, 6)):
        db.add(
            Report(
                shop_id=shop.id,
                kind="queue_size",
                value=4,
                reporter_hash=f"demo-112-r{n}",
                source="caller",
                weight=1.0,
                scored=True,
                created_at=now - timedelta(minutes=minutes),
            )
        )


# Typical wait (minutes) by hour for the version 3 demo shops' four weeks of history.
HISTORY_PATTERN = {
    "112": {8: 30, 9: 35, 10: 25, 11: 15, 16: 12, 17: 10, 18: 18, 19: 8},
    "115": {8: 40, 9: 45, 10: 35, 11: 25, 16: 20, 17: 18, 18: 25, 19: 15},
    "109": {8: 50, 9: 55, 10: 45, 11: 30, 16: 25, 17: 20, 18: 30, 19: 20},
}


def _seed_hourly_history(db: Session, rng: random.Random) -> None:
    """Four weeks of hourly queue reports (older than 3 hours, so never "live") for the
    version 3 demo shops; enough for best-time advice with real numbers."""
    today = ist_today()
    for code, pattern in HISTORY_PATTERN.items():
        shop = db.scalars(select(Shop).where(Shop.code == code)).one()
        per_family = 60 / shop.families_per_hour
        for back in range(28, 0, -1):
            day = today - timedelta(days=back)
            busy = 1.4 if day.day <= 7 else 1.0
            for hour, wait in pattern.items():
                people = max(1, round(wait * busy * rng.uniform(0.8, 1.2) / per_family))
                db.add(
                    Report(
                        shop_id=shop.id,
                        kind="queue_size",
                        value=people,
                        reporter_hash=f"hist-{code}-{back}-{hour}",
                        source="caller",
                        weight=1.0,
                        scored=True,
                        created_at=ist_to_utc(day, time(hour, 20)),
                    )
                )


def _demo_caller(
    db: Session, shop: Shop, no: str, members: int, lang: str, name: str, key: str
) -> None:
    """Version 4 (F52): an English caller at Shop 108 and a Hindi caller at Shop 112."""
    c = Card(card_no=no, shop_id=shop.id, members=members, language=lang, state_pack="telangana")
    db.add(c)
    db.flush()
    db.add(CardHolder(card_id=c.id, display_name=name))
    db.add(DemoCard(card_id=c.id, language=lang))
    db.add(PhoneLink(phone_e164=DEMO_CALLERS[key]["phone"], card_id=c.id, source="seed"))


def reset_demo(db: Session, now: datetime | None = None) -> None:
    for model in _ALL_TABLES:
        db.execute(delete(model))
    db.commit()
    seed_demo(db, now)


def seed_if_empty(db: Session) -> bool:
    if is_empty(db):
        seed_demo(db)
        return True
    return False
