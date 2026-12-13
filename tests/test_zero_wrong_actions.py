"""Finale fix: no action is proposed on words that can also be a question; asking to move a
slot goes to the change flow; "I have come for my slot" is a check-in. The phrases here are
written for this test, not copied from the held-out corpus."""

import pytest

from app.packs import get_pack
from app.understanding import ACTION_INTENTS, understand

PACK = get_pack("telangana")


@pytest.mark.parametrize(
    "text",
    [
        "chawal aa gaya hai?",
        "ration aa gaya hai bhai",
        "gehun aaya hai dukaan pe",
        "biyyam vachinda?",
        "is there rice at the shop",
        "rice is there at my shop",
        "maal aa gaya",
    ],
)
def test_stock_question_forms_never_become_a_report(text: str) -> None:
    u = understand(text, PACK)
    assert u.intent == "stock"
    assert not ACTION_INTENTS & set(u.intents)


@pytest.mark.parametrize(
    "text",
    [
        "abhi chawal aa gaya hai",
        "rice arrived just now",
        "ippude vachindi stock",
        "main dukaan pe hoon, chawal aa gaya",
    ],
)
def test_marked_statements_stay_reports(text: str) -> None:
    assert understand(text, PACK).intent == "report_stock_in"


@pytest.mark.parametrize(
    "text",
    [
        "slot change karna hai",
        "time badalna hai mujhe",
        "time maarchandi please",
        "change my slot",
        "can you change my booking time",
        "naa slot marchandi",
        "kal wala slot badal do",
    ],
)
def test_change_requests_go_to_the_change_flow(text: str) -> None:
    u = understand(text, PACK)
    assert u.intent == "cancel_booking"
    assert "book" not in u.intents


@pytest.mark.parametrize(
    "text",
    [
        "main aa gaya hoon slot ke liye",
        "aa gayi hoon booking ke liye",
        "I have come for my slot",
        "nenu vachanu slot kosam",
    ],
)
def test_arrival_for_a_slot_is_a_checkin(text: str) -> None:
    u = understand(text, PACK)
    assert u.intent == "checkin"
    assert "book" not in u.intents


def test_question_wins_a_tie_with_an_action() -> None:
    # One word each for stock and a complaint: the question is answered, nothing is filed.
    u = understand("short ration", PACK)
    assert u.intent != "complaint"


def test_two_in_one_with_its_own_words_still_books() -> None:
    u = understand("kitne log hain, shaam ko book karo", PACK)
    assert u.intents == ["queue", "book"]


def test_complaint_with_kilos_still_a_complaint() -> None:
    assert understand("naaku 15 kilolu ichharu", PACK).intent == "complaint"
