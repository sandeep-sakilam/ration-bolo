"""Compute the numbers shown on "How it decides" and in the jury deck (F53, F55).

Nothing is typed by hand: this runs the unit tests (and the browser tests with --e2e),
the off-script corpus, and reads the load-test and paid-call logs, then writes
app/numbers.json. `make numbers` runs it; tests check the file is not stale.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

OUT = ROOT / "app" / "numbers.json"
# Tests that read the files this run feeds (numbers.json, then the deck built from it).
SELF_TESTS = (
    "tests/test_how_it_decides.py::test_numbers_file_is_computed_and_current",
    "tests/test_deck.py::test_check41_every_number_comes_from_the_build",
)


def run_tests(*target: str) -> dict[str, int]:
    """Run one pytest suite and count results from its JUnit file."""
    with tempfile.TemporaryDirectory() as tmp:
        xml = Path(tmp) / "r.xml"
        subprocess.run(
            [sys.executable, "-m", "pytest", *target, "-q", "-o", "addopts=", "-p",
             "no:cacheprovider", f"--junitxml={xml}"],
            cwd=ROOT, check=False, capture_output=True,
        )  # fmt: skip
        if not xml.exists():
            return {"passed": 0, "failed": 0, "skipped": 0}
        suite = ET.parse(xml).getroot()
        suite = suite if suite.tag == "testsuite" else suite[0]
        total, failed = int(suite.get("tests", 0)), int(suite.get("failures", 0))
        errors, skipped = int(suite.get("errors", 0)), int(suite.get("skipped", 0))
        return {
            "passed": total - failed - errors - skipped,
            "failed": failed + errors,
            "skipped": skipped,
        }


def acceptance_checks() -> int:
    text = (ROOT / "docs" / "ACCEPTANCE.md").read_text("utf-8")
    return len(re.findall(r"^\| \d+ \|", text, flags=re.M))


def offscript() -> dict[str, Any]:
    import offscript as corpus  # noqa: PLC0415

    s = corpus.summary(corpus.evaluate())
    out: dict[str, Any] = {
        "utterances": s["total"],
        "in_scope": s["in_scope"],
        "accuracy": round(s["accuracy"], 4),
        "heldout_accuracy": round(s["heldout_accuracy"], 4),
        "heldout": s["heldout"],
        "wrong_actions": s["wrong_actions"],
        "out_of_scope": s["out_of_scope"],
        "out_of_scope_safe": s["out_of_scope_safe"],
        "by_language": {k: round(v, 4) for k, v in sorted(s["by_lang"].items())},
    }
    fb = ROOT / "docs" / "eval" / "offscript_fallback.json"
    out["with_fallback"] = json.loads(fb.read_text("utf-8")) if fb.exists() else None
    return out


def loadtest() -> dict[str, Any] | None:
    text = (ROOT / "docs" / "eval" / "LOADTEST.md").read_text("utf-8")
    m = re.search(
        r"^\| (\d+) \| (\d+) \| [^|]+ \| (\d+) ms \| (\d+) ms \| (\d+) ms \| \*\*(\w+)\*\* \|",
        text,
        flags=re.M,
    )
    if not m:
        return None
    req, err, p50, p95, mx, met = m.groups()
    return {"requests": int(req), "errors": int(err), "p50_ms": int(p50), "p95_ms": int(p95),
            "max_ms": int(mx), "target_met": met == "yes"}  # fmt: skip


def paid_requests() -> int:
    text = (ROOT / "docs" / "eval" / "CALL_LOG.md").read_text("utf-8")
    return sum(int(m) for m in re.findall(r"^\|[^|]+\|[^|]+\|[^|]+\| (\d+)", text, flags=re.M))


def compute(previous: dict[str, Any], with_tests: bool, with_e2e: bool) -> dict[str, Any]:
    # The freshness tests read this file, so they are left out of the run that writes it.
    deselect = [f"--deselect={t}" for t in SELF_TESTS]
    unit = (
        run_tests("tests", "--ignore=tests/e2e", *deselect)
        if with_tests
        else previous.get("unit_tests")
    )
    e2e = run_tests("tests/e2e") if with_e2e else previous.get("browser_tests")
    return {
        "generated_at": time.strftime("%Y-%m-%d %H:%M %Z"),
        "unit_tests": unit,
        "browser_tests": e2e,
        "acceptance_checks": acceptance_checks(),
        "offscript": offscript(),
        "loadtest": loadtest(),
        "paid_requests": paid_requests(),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--e2e", action="store_true", help="also run the browser tests")
    ap.add_argument("--no-tests", action="store_true", help="keep the last test counts")
    args = ap.parse_args()
    previous = json.loads(OUT.read_text("utf-8")) if OUT.exists() else {}
    data = compute(previous, not args.no_tests, args.e2e)
    OUT.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", "utf-8")
    print(json.dumps(data, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
