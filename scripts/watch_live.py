"""Watchdog for the live link (F51). Run it during the finale:

    python scripts/watch_live.py https://ration-bolo-production.up.railway.app

Every minute it checks /health, /api/status and one scripted text conversation (with its
own demo visitor id, so it never touches what mentors see) and prints OK or a clear
failure. ``--once`` checks once and exits non-zero on failure.
"""

from __future__ import annotations

import argparse
import sys
import time
from typing import Any

import httpx

VISITOR = "watchdog0000000000"


def check(client: Any) -> list[str]:
    """Problems found (empty list = healthy). ``client`` is an httpx.Client or TestClient."""
    problems: list[str] = []
    try:
        health = client.get("/health")
        if health.status_code != 200 or health.json().get("status") != "ok":
            problems.append(f"/health returned {health.status_code}")
        status = client.get("/api/status")
        if status.status_code != 200:
            problems.append(f"/api/status returned {status.status_code}")
        else:
            for svc in status.json().get("services", []):
                if svc.get("state") == "degraded":
                    problems.append(f"{svc['provider']} is degraded (circuit breaker open)")
        client.cookies.set("rb_visitor", VISITOR)
        r = client.post("/api/sim/start", json={"caller": "lakshmi"})
        if r.status_code != 200 or "0421" not in r.json().get("text", ""):
            problems.append(f"simulator start failed ({r.status_code})")
        else:
            sid = r.json()["session_id"]
            r = client.post(f"/api/sim/{sid}/text", json={"text": "Avunu"})
            r = client.post(f"/api/sim/{sid}/text", json={"text": "Maa shop ki biyyam vachaya?"})
            text = r.json().get("text", "") if r.status_code == 200 else ""
            if "biyyam" not in text.lower() and "rice" not in text.lower():
                problems.append(f"scripted conversation gave an unexpected reply: {text[:80]!r}")
    except (httpx.HTTPError, ValueError) as exc:
        problems.append(f"unreachable: {type(exc).__name__}: {exc}")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url", help="live link, e.g. https://ration-bolo-production.up.railway.app")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--interval", type=int, default=60)
    args = ap.parse_args()
    with httpx.Client(base_url=args.url.rstrip("/"), timeout=15) as client:
        while True:
            t0 = time.monotonic()
            problems = check(client)
            stamp = time.strftime("%H:%M:%S")
            took = f"{(time.monotonic() - t0) * 1000:.0f} ms"
            if problems:
                print(f"{stamp} FAIL ({took}):", *problems, sep="\n  - ", flush=True)
            else:
                print(f"{stamp} OK ({took})", flush=True)
            if args.once:
                return 1 if problems else 0
            time.sleep(max(1, args.interval - (time.monotonic() - t0)))


if __name__ == "__main__":
    sys.exit(main())
