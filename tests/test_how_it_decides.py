"""F53: the "How it decides" page, its decision trace and its computed numbers."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from app import crowd, slots
from app.config import Settings
from app.howitdecides import NUMBERS_FILE
from app.main import create_app

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import build_numbers  # noqa: E402  (scripts/build_numbers.py)


def test_page_is_linked_from_every_page(client: TestClient) -> None:
    page = client.get("/how-it-decides")
    assert page.status_code == 200 and "<h2>How it decides</h2>" in page.text
    for path in ("/simulator", "/dealer", "/metrics", "/admin", "/shop/108"):
        assert 'href="/how-it-decides"' in client.get(path).text, path


def test_no_call_yet(client: TestClient) -> None:
    data = client.get("/api/how-it-decides").json()
    assert data["last_call"] is None
    assert {r["name"] for r in data["rules"]} >= {
        "Slots and walk-ins",
        "One booking per card a month",
        "Machine down pauses booking",
        "Nothing saved without a yes",
        "Complaints escalate",
        "Shop levels 0, 1, 2",
        "When a report is believed",
    }
    names = [s["name"] for s in data["sources"]]
    assert names == [
        "State data (simulated)",
        "Dealer updates",
        "Cardholder reports",
        "Public sales data (demo fixture)",
    ]


def test_rules_quote_the_code() -> None:
    from app.howitdecides import rules

    text = " ".join(r["text"] for r in rules())
    assert f"{slots.WINDOW_MINUTES}-minute windows" in text
    assert f"within {crowd.AGREE_WINDOW_MIN:.0f} minutes" in text
    assert "7 days" in text


def test_trace_of_the_last_call(client: TestClient) -> None:
    sid = client.post("/api/sim/start", json={"caller": "lakshmi"}).json()["session_id"]
    client.post(f"/api/sim/{sid}/text", json={"text": "Avunu", "engine": "browser"})
    client.post(f"/api/sim/{sid}/text", json={"text": "Biyyam unda?", "engine": "browser"})
    client.post(f"/api/sim/{sid}/text", json={"text": "Repu poddhuna book cheyyandi"})
    client.post(f"/api/sim/{sid}/digit", json={"key": "1"})
    call = client.get("/api/how-it-decides").json()["last_call"]
    assert call["session_id"] == sid and call["channel"] == "simulator"
    turns = call["turns"]
    assert [t["transcript"] for t in turns] == [
        "Avunu",
        "Biyyam unda?",
        "Repu poddhuna book cheyyandi",
        "[keypad 1]",
    ]
    yes, stock, book, key = turns
    assert yes["yes"] is True and yes["engine"] == "browser"
    assert stock["intent"] == "stock" and stock["source"] == "rules"
    assert stock["rule"].startswith("Your family's share") and stock["data"]
    assert stock["reply"] and stock["ms"] >= 0 and stock["confidence"] > 0
    assert book["intent"] == "book" and book["reply"] == "Repu 10:20 ki, sare na?"
    assert key["engine"] == "keypad" and "booking_created" in key["actions"]


def test_trace_masks_card_and_phone_digits(client: TestClient) -> None:
    sid = client.post("/api/sim/start", json={"caller": "lakshmi"}).json()["session_id"]
    client.post(f"/api/sim/{sid}/text", json={"text": "my card is 0421 phone 9000004401"})
    raw = json.dumps(client.get("/api/how-it-decides").json()["last_call"])
    assert "0421" not in raw and "9000004401" not in raw and "[number]" in raw


def test_a_specific_call_and_the_newest_call(client: TestClient) -> None:
    first = client.post("/api/sim/start", json={"caller": "lakshmi"}).json()["session_id"]
    client.post(f"/api/sim/{first}/text", json={"text": "Avunu"})
    second = client.post("/api/sim/start", json={"caller": "salma"}).json()["session_id"]
    client.post(f"/api/sim/{second}/text", json={"text": "Avunu"})
    assert client.get("/api/how-it-decides").json()["last_call"]["session_id"] == second
    data = client.get(f"/api/how-it-decides?session_id={first}").json()
    assert data["last_call"]["session_id"] == first


def test_visitors_see_only_their_own_calls(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'shared.db'}"
    settings = Settings(_env_file=None, database_url=url, scheduler_enabled=False)  # type: ignore[call-arg]
    with TestClient(create_app(settings)) as c:
        c.cookies.set("rb_visitor", "aaaaaaaaaaaa1111")
        sid = c.post("/api/sim/start", json={"caller": "lakshmi"}).json()["session_id"]
        c.post(f"/api/sim/{sid}/text", json={"text": "Avunu"})
        assert c.get("/api/how-it-decides").json()["last_call"] is not None
        c.cookies.set("rb_visitor", "bbbbbbbbbbbb2222")
        assert c.get("/api/how-it-decides").json()["last_call"] is None


def test_numbers_file_is_computed_and_current() -> None:
    """app/numbers.json comes from scripts/build_numbers.py; the parts that can be recomputed
    quickly must match the build exactly (run `make numbers` after changing them)."""
    saved = json.loads(NUMBERS_FILE.read_text("utf-8"))
    assert saved["acceptance_checks"] == build_numbers.acceptance_checks()
    assert saved["loadtest"] == build_numbers.loadtest()
    assert saved["paid_requests"] == build_numbers.paid_requests()
    live = build_numbers.offscript()
    assert saved["offscript"] == live
    assert saved["unit_tests"]["passed"] > 300
    assert saved["browser_tests"]["passed"] >= 30


def test_numbers_are_served(client: TestClient) -> None:
    numbers = client.get("/api/how-it-decides").json()["numbers"]
    assert numbers["offscript"]["utterances"] == 572
