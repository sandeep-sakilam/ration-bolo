"""Provider circuit breakers (F51).

Every external provider (speech-to-text, reply voice, language model, messaging) is
called through a breaker: after 3 failures within 60 s the provider is skipped for
2 minutes and the next one in the fallback ladder is used (simulator speech: Wispr →
Sarvam → the browser's own recognition; reply voice: Sarvam → the browser's voice). The
caller sees one short notice, never an error page. ``/api/status`` shows each provider
as live, degraded or off.
"""

from __future__ import annotations

import random
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.clock import now_utc

FAILURES = 3
WINDOW = timedelta(seconds=60)
COOLDOWN = timedelta(minutes=2)


@dataclass
class Breaker:
    name: str
    failures: deque[datetime] = field(default_factory=deque)
    open_until: datetime | None = None
    opened: int = 0  # how many times it has opened (shown on status)

    def available(self, now: datetime | None = None) -> bool:
        now = now or now_utc()
        if self.open_until and now >= self.open_until:
            self.open_until = None
            self.failures.clear()
        return self.open_until is None

    def record(self, ok: bool, now: datetime | None = None) -> bool:
        """Record a call; True when this failure opened the breaker."""
        now = now or now_utc()
        if ok:
            self.failures.clear()
            return False
        self.failures.append(now)
        while self.failures and now - self.failures[0] > WINDOW:
            self.failures.popleft()
        if len(self.failures) >= FAILURES and self.open_until is None:
            self.open_until = now + COOLDOWN
            self.opened += 1
            return True
        return False

    @property
    def state(self) -> str:
        return "live" if self.available() else "degraded"


_LOCK = threading.RLock()
_BREAKERS: dict[str, Breaker] = {}


def breaker(name: str) -> Breaker:
    with _LOCK:
        return _BREAKERS.setdefault(name, Breaker(name))


def available(name: str) -> bool:
    return breaker(name).available()


def record(name: str, ok: bool) -> bool:
    with _LOCK:
        return breaker(name).record(ok)


def state(name: str) -> str:
    return breaker(name).state


def reset() -> None:
    """Tests and Reset demo: forget all failures."""
    with _LOCK:
        _BREAKERS.clear()


def with_retry[T](fn: Callable[[], T], is_ok: Callable[[T], bool], retries: int = 1) -> T:
    """Call ``fn``; if the result is not ok (or it raises), retry once after a short random
    pause. Only for idempotent calls (transcription, reply voice), never for messaging."""
    attempt = 0
    while True:
        try:
            result = fn()
            if is_ok(result) or attempt >= retries:
                return result
        except Exception:
            if attempt >= retries:
                raise
        attempt += 1
        time.sleep(random.uniform(0.05, 0.25))
