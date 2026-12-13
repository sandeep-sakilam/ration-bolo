"""Off-script understanding report (F49, F50).

Runs the off-script corpus (tests/fixtures/offscript/corpus.jsonl) through the real
understanding code, with no network, and writes docs/eval/OFFSCRIPT.md: accuracy per
language and per intent, confusion pairs, wrong actions and every failure. The held-out
ids (heldout.txt) were chosen before any fixes and are reported separately.

    python scripts/offscript.py            # rules only
    python scripts/offscript.py --fallback # rules, then the language-model fallback (F50)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.packs import get_pack  # noqa: E402
from app.understanding import ACTION_INTENTS, Understanding, understand  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "offscript"
NO_INTENT = {"out_of_scope", "unclear"}
LANG_NAMES = {"en": "English", "hi": "Hindi / Hinglish", "te": "Telugu / Tenglish",
              "ur": "Urdu-flavoured Hindi", "hard": "Hard cases"}  # fmt: skip


@dataclass
class Result:
    item: dict[str, Any]
    predicted: list[str]
    slots: dict[str, Any]
    ok: bool
    wrong_action: bool
    slots_ok: bool
    heldout: bool
    source: str = "rules"
    confidence: float = 0.0
    latency_ms: float = 0.0
    asked: bool = False  # sent to the language-model fallback
    added_ms: float = 0.0  # time the fallback request added to this turn
    extra: dict[str, Any] = field(default_factory=dict)


def load() -> tuple[list[dict[str, Any]], set[str]]:
    items = [
        json.loads(line)
        for line in (FIXTURES / "corpus.jsonl").read_text("utf-8").splitlines()
        if line.strip()
    ]
    heldout = set((FIXTURES / "heldout.txt").read_text().split())
    return items, heldout


def predicted_intents(item: dict[str, Any], u: Understanding) -> list[str]:
    if item.get("context") == "confirm":
        if u.no:
            return ["no"]
        if u.yes:
            return ["yes"]
    return list(u.intents)


def expected_intents(item: dict[str, Any]) -> list[str]:
    return [i for i in item["expect"]["intents"] if i not in NO_INTENT]


def check_slots(item: dict[str, Any], u: Understanding) -> bool:
    exp = item["expect"]
    if exp.get("day") and u.day != exp["day"]:
        return False
    if exp.get("session") and u.session != exp["session"]:
        return False
    if exp.get("kilos") is not None and u.kilos != exp["kilos"] and exp["kilos"] not in u.numbers:
        return False
    return not (exp.get("people") is not None and exp["people"] not in u.numbers)


def evaluate(fallback: Any = None) -> list[Result]:
    pack = get_pack("telangana")
    items, heldout = load()
    results = []
    for item in items:
        t0 = time.perf_counter()
        u = understand(item["text"], pack)
        source, confidence = "rules", u.confidence
        asked, added = False, 0.0
        if fallback is not None and fallback.needed(u):
            before = fallback.requests
            u2 = fallback.resolve(item["text"], u, pack)
            asked = True
            added = fallback.last_ms if fallback.requests > before else 0.0
            if u2 is not None:
                u, source, confidence = u2, "language model fallback", u2.confidence
        latency = (time.perf_counter() - t0) * 1000
        pred = predicted_intents(item, u)
        exp = expected_intents(item)
        ok = pred == exp
        wrong = any(p in ACTION_INTENTS and p not in item["expect"]["intents"] for p in pred)
        slots = {"day": u.day, "session": u.session, "kilos": u.kilos, "numbers": u.numbers}
        results.append(Result(item, pred, slots, ok, wrong, check_slots(item, u),
                              item["id"] in heldout, source, confidence, latency, asked, added))  # fmt: skip
    return results


def fallback_note(d: dict[str, Any], saved: bool = False) -> str:
    """What the real fallback run measured, from docs/eval/offscript_fallback.json."""
    when = f" Last real run: {d['date']}, with the rules as they were then." if saved else ""
    return (
        f"Fallback adapter: **{d['adapter']}** ({d['requests']} real requests, "
        f"{d.get('failures', 0)} failed or timed out). Sent to the model: "
        f"{100 * d['fallback_share']:.1f}% of turns; answered with a valid intent: "
        f"{100 * d.get('resolved_share', 0):.1f}% of turns. Added latency on turns sent to it: "
        f"median {d['median_ms']} ms, p95 {d['p95_ms']} ms. With the fallback, the 90% held-out "
        f"target is {met(d['heldout_accuracy'] >= 0.9)} ({100 * d['heldout_accuracy']:.1f}%) and "
        f"wrong actions are {d['wrong_actions']}.{when}"
    )


def met(ok: bool) -> str:
    return "met" if ok else "**not met**"


def pct(a: int, b: int) -> str:
    return f"{100 * a / b:.1f}%" if b else "–"


def summary(results: list[Result]) -> dict[str, Any]:
    in_scope = [r for r in results if expected_intents(r.item)]
    by_lang: dict[str, list[Result]] = defaultdict(list)
    for r in in_scope:
        by_lang[r.item["lang"]].append(r)
    held = [r for r in in_scope if r.heldout]
    out = [r for r in results if not expected_intents(r.item)]
    return {
        "total": len(results),
        "in_scope": len(in_scope),
        "correct": sum(r.ok for r in in_scope),
        "accuracy": sum(r.ok for r in in_scope) / max(1, len(in_scope)),
        "heldout_accuracy": sum(r.ok for r in held) / max(1, len(held)),
        "heldout": len(held),
        "by_lang": {k: sum(r.ok for r in v) / len(v) for k, v in by_lang.items()},
        "wrong_actions": sum(r.wrong_action for r in results),
        "out_of_scope_safe": sum(
            not r.predicted or r.predicted[0].startswith("info_") or r.predicted == ["human"]
            for r in out
        ),
        "out_of_scope": len(out),
        "fallback_share": sum(r.asked for r in results) / max(1, len(results)),
        "resolved_share": sum(r.source != "rules" for r in results) / max(1, len(results)),
    }


def report(results: list[Result], fallback_results: list[Result] | None, note: str) -> str:
    s = summary(results)
    lines = ["# Off-script understanding report", "",
             "Generated by `make offscript` (scripts/offscript.py) from "
             "`tests/fixtures/offscript/corpus.jsonl`. No network: the rules run locally; "
             "the language-model column uses the configured fallback adapter.", "",
             f"Corpus: **{s['total']} utterances** ({s['in_scope']} in scope, {s['out_of_scope']} "
             f"out of scope or unclear). Held-out set: {s['heldout']} in-scope utterances "
             "(20% of the corpus, chosen by id before any fixes and never used to tune the rules).", ""]  # fmt: skip
    saved_file = ROOT / "docs" / "eval" / "offscript_fallback.json"
    saved = json.loads(saved_file.read_text("utf-8")) if saved_file.exists() else {}
    if saved.get("adapter") != "sarvam":
        saved = {}
    rows = [("Rules only", s)]
    if fallback_results is None and saved:
        note = fallback_note(saved, saved=True)
    if fallback_results is not None:
        rows.append(("Rules + language-model fallback", summary(fallback_results)))
    lines += ["## Headline", "", "| Run | In-scope accuracy | Held-out accuracy | Wrong actions | Out-of-scope handled safely | Turns needing fallback |",
              "| --- | --- | --- | --- | --- | --- |"]  # fmt: skip
    base_file = ROOT / "docs" / "eval" / "offscript_baseline.json"
    if base_file.exists():
        b = json.loads(base_file.read_text())
        lines.append(f"| Before the F49 fixes (same corpus, baseline) | {100 * b['accuracy']:.1f}% | "
                     f"{100 * b['heldout_accuracy']:.1f}% | {b['wrong_actions']} | – | – |")  # fmt: skip
    for name, x in rows:
        lines.append(f"| {name} | {100 * x['accuracy']:.1f}% ({x['correct']}/{x['in_scope']}) | "
                     f"{100 * x['heldout_accuracy']:.1f}% | {x['wrong_actions']} | "
                     f"{x['out_of_scope_safe']}/{x['out_of_scope']} | "
                     f"{'–' if name == 'Rules only' else f'{100 * x["fallback_share"]:.1f}%'} |")  # fmt: skip
    if fallback_results is None and saved:
        lines.append(f"| Rules + language-model fallback (last real run, {saved['date']}, rules as they were then) | "
                     f"{100 * saved['accuracy']:.1f}% | {100 * saved['heldout_accuracy']:.1f}% | "
                     f"{saved['wrong_actions']} | – | {100 * saved['fallback_share']:.1f}% |")  # fmt: skip
    lines += [
        "",
        "**Targets (F49):** at least 90% in-scope accuracy overall and 85% in each language "
        f"({met(s['accuracy'] >= 0.9 and min(s['by_lang'].values()) >= 0.85)}); zero wrong "
        f"actions on the whole corpus ({met(s['wrong_actions'] == 0)}) and the held-out set at "
        f"the same level as the whole corpus ({met(s['heldout_accuracy'] >= s['accuracy'])}: "
        "see the failures list). A *wrong action* here means the rules "
        "picked an action intent (book, complaint, cancel, report, check-in) the caller did not "
        "mean. In the live dialogue every action is still read back and saved only after a "
        "spoken yes, so a wrong guess asks a wrong question but cannot save anything on its own.",
        "",
        "**Held-out honesty (finale fix):** two of the three wrong actions left after F57 were "
        'held-out items (a request to change a slot, and "I have come for my slot"). The fix '
        "request named those patterns, so they were fixed by general rules (a change word next "
        "to a booking word goes to the change flow; an arrival said in the first person is a "
        "check-in; an action that ties with a question on the same words is not proposed). "
        'The phrases the request named ("aa gayi hoon", "slot change") were added '
        "as general vocabulary; the held-out sentences were not copied into the tests, which "
        "use new phrasings. For those two patterns the held-out figure is no longer fully "
        "unseen.",
        "",
        note,
        "",
        "## Accuracy per language",
        "",
        "| Language | Rules only | Rules + fallback |",
        "| --- | --- | --- |",
    ]
    fb_lang = summary(fallback_results)["by_lang"] if fallback_results else saved.get("by_lang", {})
    for lang, acc in sorted(s["by_lang"].items()):
        with_fb = f"{100 * fb_lang[lang]:.1f}%" if lang in fb_lang else "–"
        lines.append(f"| {LANG_NAMES.get(lang, lang)} | {100 * acc:.1f}% | {with_fb} |")
    per_intent: dict[str, list[Result]] = defaultdict(list)
    for r in results:
        for i in expected_intents(r.item) or ["(none: out of scope / unclear)"]:
            per_intent[i].append(r)
    lines += [
        "",
        "## Accuracy per expected intent (rules only)",
        "",
        "| Intent | Utterances | Correct |",
        "| --- | --- | --- |",
    ]
    for i, rs in sorted(per_intent.items()):
        good = sum(
            (
                r.ok
                if expected_intents(r.item)
                else not r.wrong_action
                and (
                    not r.predicted
                    or r.predicted[0].startswith("info_")
                    or r.predicted == ["human"]
                )
            )
            for r in rs
        )
        lines.append(f"| {i} | {len(rs)} | {pct(good, len(rs))} |")
    conf = Counter(
        (" + ".join(expected_intents(r.item)) or "none", " + ".join(r.predicted) or "none")
        for r in results
        if not r.ok and expected_intents(r.item)
    )
    lines += ["", "## Confusion pairs (expected → predicted, rules only)", ""]
    lines += [f"- {e} → {p}: {n}" for (e, p), n in conf.most_common()] or ["- none"]
    slot_rs = [
        r
        for r in results
        if r.ok
        and any(
            r.item["expect"].get(k) not in (None, "") for k in ("day", "session", "kilos", "people")
        )
    ]
    lines += [
        "",
        f"Slots (day, session, kilos, people) correct on {pct(sum(r.slots_ok for r in slot_rs), len(slot_rs))} of the correctly understood utterances that carry them.",
        "",
    ]
    fails = [r for r in results if (not r.ok and expected_intents(r.item)) or r.wrong_action]
    lines += [
        f"## Every failure, rules only ({len(fails)})",
        "",
        "| id | held-out | text | expected | predicted | wrong action |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in fails:
        text = r.item["text"].replace("|", "/")
        lines.append(
            f"| {r.item['id']} | {'yes' if r.heldout else ''} | {text} | {' + '.join(r.item['expect']['intents'])} | {' + '.join(r.predicted) or 'none'} | {'**yes**' if r.wrong_action else ''} |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--fallback", action="store_true", help="also run with the language-model fallback"
    )
    ap.add_argument("--check", action="store_true", help="exit 1 unless the F49 targets pass")
    args = ap.parse_args()
    results = evaluate()
    note = (
        "**Language-model fallback: not part of this run** (rules only, no network). To add "
        "the fallback column, run "
        "`LLM_FALLBACK=on SARVAM_API_KEY=<key> python scripts/offscript.py --fallback` "
        "(at most 300 requests; each run is appended to `docs/eval/CALL_LOG.md`)."
    )
    fb_results = None
    if args.fallback:
        from app.llm import build_fallback  # noqa: PLC0415

        fallback = build_fallback()
        if fallback.name == "mock":
            note = (
                "**Language-model fallback: not run.** `SARVAM_API_KEY` is not available in this "
                "environment, so no real requests were made. To add the fallback column, run: "
                "`LLM_FALLBACK=on SARVAM_API_KEY=<key> python scripts/offscript.py --fallback` "
                "(at most 300 requests, set by `LLM_CALL_BUDGET`; each run is appended to "
                "`docs/eval/CALL_LOG.md`)."
            )
            (ROOT / "docs" / "eval" / "OFFSCRIPT.md").write_text(
                report(results, None, note), "utf-8"
            )
            print("fallback not run: SARVAM_API_KEY not set")
            return 0
        fb_results = evaluate(fallback)
        with (ROOT / "docs" / "eval" / "CALL_LOG.md").open("a", encoding="utf-8") as log:
            log.write(
                f"| {time.strftime('%Y-%m-%d %H:%M')} | F50 corpus evaluation | {fallback.name} | {fallback.requests} |\n"
            )
        lat = sorted(r.added_ms for r in fb_results if r.asked and r.added_ms)
        fs = summary(fb_results)
        (ROOT / "docs" / "eval" / "offscript_fallback.json").write_text(
            json.dumps({"adapter": fallback.name, "requests": fallback.requests,
                        "failures": fallback.failures, "date": time.strftime("%Y-%m-%d"),
                        "accuracy": round(fs["accuracy"], 4),
                        "heldout_accuracy": round(fs["heldout_accuracy"], 4),
                        "wrong_actions": fs["wrong_actions"],
                        "by_lang": {k: round(v, 4) for k, v in fs["by_lang"].items()},
                        "fallback_share": round(fs["fallback_share"], 4),
                        "resolved_share": round(fs["resolved_share"], 4),
                        "median_ms": round(lat[len(lat) // 2]) if lat else 0,
                        "p95_ms": round(lat[int(len(lat) * 0.95)]) if lat else 0}) + "\n",
            "utf-8",
        )  # fmt: skip
        note = fallback_note(
            json.loads((ROOT / "docs" / "eval" / "offscript_fallback.json").read_text("utf-8"))
        )
    (ROOT / "docs" / "eval" / "OFFSCRIPT.md").write_text(report(results, fb_results, note), "utf-8")
    s = summary(results)
    print(json.dumps({k: (round(v, 4) if isinstance(v, float) else v) for k, v in s.items() if k != "by_lang"}),
          {k: round(v, 3) for k, v in s["by_lang"].items()})  # fmt: skip
    if args.check:
        passed = (s["accuracy"] >= 0.90 and min(s["by_lang"].values()) >= 0.85
                  and s["heldout_accuracy"] >= 0.90 and s["wrong_actions"] == 0)  # fmt: skip
        return 0 if passed else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
