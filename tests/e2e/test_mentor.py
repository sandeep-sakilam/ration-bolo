"""F52: mentor-ready simulator on a 360 px phone screen (acceptance check 39)."""

from __future__ import annotations

from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import Browser, expect

TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]


def test_check39_first_visit_tasks_drawer_on_a_phone(browser: Browser, server: str) -> None:
    context = browser.new_context(base_url=server, viewport={"width": 360, "height": 740})
    page = context.new_page()
    page.goto("/simulator")
    guide = page.locator("#guide")
    expect(guide).to_be_visible()
    expect(guide).to_contain_text("English, Hindi or Telugu")
    violations = (
        Axe().run(page, options={"runOnly": {"type": "tag", "values": TAGS}}).response["violations"]
    )
    assert violations == []
    page.click("#guide-close")
    expect(guide).to_be_hidden()
    # A try-it task: the sample phrase starts the call and fills the text box.
    page.locator("#tasks .say").first.click()
    log = page.locator("#log")
    expect(log).to_contain_text("0421")
    expect(page.locator("#textbox")).to_have_value("Maa shop ki biyyam vachaya?")
    page.fill("#textbox", "Avunu")
    page.click("#send")
    expect(log).to_contain_text("sahayam")
    page.fill("#textbox", "Maa shop ki biyyam vachaya?")
    page.click("#send")
    expect(log).to_contain_text("24 kilolu")
    drawer = page.locator("#log .bubble.app details.why").last
    drawer.locator("summary").click()
    for label in ("Speech engine", "Understood", "Confidence", "Decided by", "Rule"):
        expect(drawer).to_contain_text(label)
    expect(drawer).to_contain_text("stock")
    expect(drawer).to_contain_text("members × kilos per person")
    expect(page.locator("#tasks .task.done").first).to_contain_text("Check rice (done)")
    assert page.evaluate("document.documentElement.scrollWidth") <= 360  # no horizontal scroll
    violations = (
        Axe().run(page, options={"runOnly": {"type": "tag", "values": TAGS}}).response["violations"]
    )
    assert [v["id"] for v in violations] == []
    # The guide can be reopened.
    page.click("#guide-open")
    expect(guide).to_be_visible()
    # F53: the same call, turn by turn, on "How it decides" (same visitor, same phone screen).
    page.goto("/how-it-decides")
    trace = page.locator("#trace")
    expect(trace).to_contain_text("Maa shop ki biyyam vachaya?")
    expect(trace).to_contain_text("members × kilos per person")
    expect(page.locator("#ladders .ladder")).to_have_count(5)
    expect(page.locator("#numbers .kpi")).to_have_count(8)
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    violations = (
        Axe().run(page, options={"runOnly": {"type": "tag", "values": TAGS}}).response["violations"]
    )
    assert [v["id"] for v in violations] == []
    context.close()


def test_new_callers_english_and_hindi(browser: Browser, server: str) -> None:
    context = browser.new_context(base_url=server)
    page = context.new_page()
    page.goto("/simulator")
    page.select_option("#caller", "ravi")
    expect(page.locator("#tasks .say").first).to_have_text("“Has rice come at my shop?”")
    page.click("#start")
    expect(page.locator("#log")).to_contain_text("Card ending 0644, right?")
    page.click("#hangup")
    page.select_option("#caller", "imran")
    page.click("#start")
    expect(page.locator("#log")).to_contain_text("0311")
    context.close()
