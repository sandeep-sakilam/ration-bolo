"""Per-visitor demo sessions (F51).

Many mentors use the live link at once. In demo mode each browser gets its own demo
database (SQLite, copied from a freshly seeded template), so one visitor's calls never
change the queue, tokens, complaints or machine status another visitor sees. The browser
pages set a ``rb_visitor`` cookie (``/static/js/visitor.js``); with ``rb_shared=1`` (the
dealer dashboard's "Shared demo" switch) the visitor uses the shared database instead.
Requests without the cookie (phone and WhatsApp webhooks, tests, scripts) always use the
shared database. Visitor databases idle for 30 minutes are deleted.
"""

from __future__ import annotations

import re
import shutil
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.clock import ist_today, now_utc
from app.db import init_db, make_engine, make_sessionmaker

COOKIE, SHARED_COOKIE = "rb_visitor", "rb_shared"
IDLE = timedelta(minutes=30)
TEMPLATE_MAX_AGE = timedelta(minutes=30)
MAX_OPEN = 48
_ID = re.compile(r"^[a-z0-9]{12,40}$")


@dataclass
class _Visitor:
    engine: Engine
    factory: sessionmaker[Session]
    last_used: float


class VisitorDatabases:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.open: OrderedDict[str, _Visitor] = OrderedDict()
        self.template_made: tuple[datetime, object] | None = None
        self.created = 0

    @staticmethod
    def valid(visitor_id: str | None) -> bool:
        return bool(visitor_id and _ID.match(visitor_id))

    def _template(self) -> Path:
        path = self.folder / "template.db"
        now = now_utc()
        fresh = (
            self.template_made is not None
            and now - self.template_made[0] < TEMPLATE_MAX_AGE
            and self.template_made[1] == ist_today(now)
            and path.exists()
        )
        if not fresh:
            from app.seed import seed_demo  # noqa: PLC0415 (seed imports the app models)

            tmp = self.folder / f"template-{int(time.time() * 1000)}.tmp"
            engine = make_engine(f"sqlite:///{tmp}")
            init_db(engine)
            with make_sessionmaker(engine)() as db:
                seed_demo(db, now)
                db.commit()
            with engine.connect() as conn:
                conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
            engine.dispose()
            for extra in (tmp.with_name(tmp.name + "-wal"), tmp.with_name(tmp.name + "-shm")):
                extra.unlink(missing_ok=True)
            tmp.replace(path)
            self.template_made = (now, ist_today(now))
        return path

    def factory(self, visitor_id: str) -> sessionmaker[Session]:
        with self.lock:
            hit = self.open.get(visitor_id)
            if hit is not None:
                hit.last_used = time.time()
                self.open.move_to_end(visitor_id)
                return hit.factory
            path = self.folder / f"v-{visitor_id}.db"
            if not path.exists() or time.time() - path.stat().st_mtime > IDLE.total_seconds():
                shutil.copyfile(self._template(), path)
                self.created += 1
            engine = make_engine(f"sqlite:///{path}")
            init_db(engine)  # new tables in a newer build appear in old copies too
            visitor = _Visitor(engine, make_sessionmaker(engine), time.time())
            self.open[visitor_id] = visitor
            while len(self.open) > MAX_OPEN:
                _, old = self.open.popitem(last=False)
                old.engine.dispose()
            return visitor.factory

    def cleanup(self) -> int:
        """Delete visitor databases idle for more than 30 minutes."""
        removed = 0
        cutoff = time.time() - IDLE.total_seconds()
        with self.lock:
            for vid, visitor in list(self.open.items()):
                if visitor.last_used < cutoff:
                    visitor.engine.dispose()
                    del self.open[vid]
            for path in self.folder.glob("v-*.db*"):
                vid = path.name[2:].split(".db")[0]
                if vid not in self.open and path.stat().st_mtime < cutoff:
                    path.unlink(missing_ok=True)
                    removed += 1
        return removed

    def active(self) -> int:
        return len(self.open)
