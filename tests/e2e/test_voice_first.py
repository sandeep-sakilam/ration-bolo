"""F54 (acceptance check 40): every core task by voice alone, barge-in, dealer voice updates.

A browser speech mock stands in for the microphone: recognition waits until the test
"speaks" a phrase (window.__say), and speech synthesis "plays" each reply for a while so
barge-in can be tested. After the first mic press there is no other tap in a task.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, expect

SPEECH_MOCK = """
(() => {
  window.__queue = []; window.__spoken = []; window.__cancels = 0; window.__listens = 0;
  window.__speakMs = 150;
  window.__say = (t) => window.__queue.push(t);
  class FakeRecognition {
    start() {
      window.__listens++;
      this._t = setInterval(() => {
        if (!window.__queue.length) return;
        clearInterval(this._t);
        const text = window.__queue.shift();
        if (this.onresult) this.onresult({ results: [[{ transcript: text }]] });
        if (this.onend) this.onend();
      }, 40);
    }
    stop() { clearInterval(this._t); if (this.onend) this.onend(); }
    abort() { this.stop(); }
  }
  window.SpeechRecognition = FakeRecognition;
  window.webkitSpeechRecognition = FakeRecognition;
  const synth = {
    speaking: false, pending: false, _u: null, _t: null,
    speak(u) {
      window.__spoken.push(u.text); this.speaking = true; this._u = u;
      this._t = setTimeout(() => {
        this.speaking = false; const x = this._u; this._u = null;
        if (x && x.onend) x.onend();
      }, window.__speakMs);
    },
    cancel() {
      window.__cancels++; clearTimeout(this._t); this.speaking = false; this._u = null;
    },
    getVoices() { return []; },
    addEventListener() {},
  };
  Object.defineProperty(window, "speechSynthesis", { value: synth, configurable: true });
  window.SpeechSynthesisUtterance = function (text) { this.text = text; };
})();
"""


@pytest.fixture
def ctx(browser: Browser, server: str) -> Iterator[BrowserContext]:
    context = browser.new_context(base_url=server)
    context.add_init_script(SPEECH_MOCK)
    yield context
    context.close()


def _say(page: Page, text: str) -> None:
    page.evaluate("t => window.__say(t)", text)


def _call(page: Page, caller: str = "lakshmi") -> None:
    page.goto("/simulator")
    page.select_option("#caller", caller)
    page.click("#start")
    expect(page.locator("#log .bubble.app")).to_have_count(1)
    page.click("#mic")  # the only tap: from here the call is hands-free


def _reply(page: Page, text: str) -> None:
    expect(page.locator("#log .bubble.app").last).to_contain_text(text)


def test_check40_caller_tasks_by_voice_alone(ctx: BrowserContext) -> None:
    page = ctx.new_page()
    _call(page)
    steps = [
        ("Avunu", "Meeku ela sahayam cheyali?"),
        ("Maa shop ki biyyam vachaya?", "24 kilolu"),
        ("Ippudu entha mandi unnaru?", "18 mandi mundu unnaru, sumaru 36 nimishalu."),
        ("Repu poddhuna book cheyyandi", "Repu 10:20 ki, sare na?"),
        ("Avunu", "B-036"),
        ("time maarchandi", "cancel cheyyala?"),
        ("Avunu", "Kotha time cheppandi"),
        ("Repu saayantram", "sare na?"),
        ("Avunu", "Booking ayindi"),
        ("Naaku 15 kilolu ichharu", "15 kilolu, sare na?"),
        ("Avunu", "Complaint"),
        ("Evarito matladali", "Dealer ni shop lo kalavavachu"),
    ]
    for said, expected in steps:
        _say(page, said)
        _reply(page, expected)
    # Every turn was heard by (mock) browser speech; nothing was typed or pressed.
    assert page.locator("#log .bubble.me .meta", has_text="typed").count() == 0
    assert page.evaluate("window.__listens") >= len(steps)
    # The decision trace shows the same call, all spoken.
    page.goto("/how-it-decides")
    expect(page.locator("#trace")).to_contain_text("time maarchandi")
    page.goto("/metrics")
    expect(page.locator("#kpis")).to_contain_text("of completed tasks done by voice alone")


def test_check40_barge_in_stops_the_reply_and_listens(ctx: BrowserContext) -> None:
    page = ctx.new_page()
    page.goto("/simulator")
    page.click("#start")
    expect(page.locator("#log .bubble.app")).to_have_count(1)
    page.evaluate("window.__speakMs = 60000")  # a long reply still playing
    page.click("#mic")
    _say(page, "Avunu")
    _reply(page, "Meeku ela sahayam cheyali?")
    expect(page.locator("#mic")).not_to_have_class("listening")  # the reply is playing
    assert page.evaluate("window.speechSynthesis.speaking") is True
    cancels = page.evaluate("window.__cancels")
    barged = int(page.evaluate("document.body.dataset.bargeIn || '0'"))
    page.click("#mic")  # speak over the reply
    assert page.evaluate("window.speechSynthesis.speaking") is False
    assert page.evaluate("window.__cancels") > cancels
    assert int(page.evaluate("document.body.dataset.bargeIn")) == barged + 1
    expect(page.locator("#mic-hint")).to_contain_text("Stopped the reply")
    _say(page, "Maa shop ki biyyam vachaya?")
    _reply(page, "24 kilolu")


def test_check40_dealer_voice_updates_then_nearby_by_voice(ctx: BrowserContext) -> None:
    dealer = ctx.new_page()
    dealer.goto("/dealer")
    expect(dealer.locator("#dash")).to_be_visible()
    flash, confirm = dealer.locator("#flash"), dealer.locator("#voice-confirm")
    waiting = dealer.evaluate("fetch('/api/dealer/overview').then(r => r.json())")["waiting"]

    def update(said: str, read_back: str, saved: str) -> None:
        dealer.click("#dealer-mic")
        _say(dealer, said)
        expect(confirm).to_contain_text(read_back)
        _say(dealer, "avunu")  # heard without another tap: the page listens for the yes
        expect(flash).to_contain_text(saved)
        expect(confirm).to_be_hidden()

    update("Biyyam aipoyindi", "rice finished", "Saved.")
    expect(dealer.locator("#dash")).to_contain_text("out")
    update("Biyyam vachindi 500 kilolu", "rice arrived, 500 kilos", "Saved.")
    update("Next", "Serve the next family", "Saved. Served")
    dealer.click("#dealer-mic")
    _say(dealer, "Entha mandi unnaru?")
    expect(flash).to_contain_text(f"{waiting - 1} families waiting")
    update("Machine down", "machine down", "Saved.")
    # A "no" changes nothing.
    dealer.click("#dealer-mic")
    _say(dealer, "Machine working")
    expect(confirm).to_contain_text("machine working")
    _say(dealer, "vaddu")
    expect(flash).to_contain_text("Not saved")
    overview = dealer.evaluate("fetch('/api/dealer/overview').then(r => r.json())")
    assert overview["shop"]["machine"] == "down" and overview["shop"]["stock"] == "in_stock"

    # The caller (same visitor) hears machine down and takes the nearby shop by voice.
    page = ctx.new_page()
    _call(page)
    _say(page, "Avunu")
    _reply(page, "sahayam")
    _say(page, "Maa shop ki biyyam vachaya?")
    _reply(page, "akkadiki veltara?")
    _say(page, "Avunu")
    _reply(page, "Sare, Shop 112.")
    # Decline also works by voice: a second call says no and hears the next option.
    page2 = ctx.new_page()
    _call(page2)
    _say(page2, "Avunu")
    _reply(page2, "sahayam")
    _say(page2, "Maa shop ki biyyam vachaya?")
    _reply(page2, "akkadiki veltara?")
    _say(page2, "Vaddu")
    _reply(page2, "Shop 115")
