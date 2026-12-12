"""FastAPI application: routes, pages and startup."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import __version__, howitdecides
from app import admin as admin_module
from app.buildinfo import build_info
from app.channels import dealer as dealer_channel
from app.channels import public as public_channel
from app.channels import simulator as simulator_channel
from app.channels import voice as voice_channel
from app.channels import whatsapp as whatsapp_channel
from app.config import Settings, get_settings
from app.db import init_db, make_engine, make_sessionmaker
from app.metrics import compute as compute_metrics
from app.packs import all_packs
from app.reminders import dashboard_rows, start_scheduler
from app.seed import seed_if_empty
from app.services import build_services
from app.visitors import VisitorDatabases

STATIC_DIR = Path(__file__).parent / "static"


class CacheStatic:
    """Cache headers for /static and /audio, as a plain ASGI middleware (cheaper on every
    request than an @app.middleware("http") hook), F51."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(("/static/", "/audio/")):
            await self.app(scope, receive, send)
            return

        async def send_cached(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("Cache-Control", "public, max-age=3600")
            await send(message)

        await self.app(scope, receive, send_cached)


def visitor_folder(database_url: str) -> Path:
    """Next to the SQLite database file (/srv/data on Railway), else ./data."""
    if database_url.startswith("sqlite") and "///" in database_url:
        path = database_url.split("///", 1)[-1]
        if path and path != ":memory:":
            return Path(path).parent / "visitors"
    return Path("data") / "visitors"


async def _sweep(visitors: VisitorDatabases) -> None:
    while True:
        await asyncio.sleep(300)
        await asyncio.to_thread(visitors.cleanup)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    packs = all_packs()  # a broken pack stops startup with a clear error
    engine = make_engine(settings.database_url)
    init_db(engine)
    factory = make_sessionmaker(engine)
    if settings.seed_demo:
        with factory() as db:
            seed_if_empty(db)

    services = build_services(settings)
    visitors = (
        VisitorDatabases(visitor_folder(settings.database_url)) if settings.demo_active else None
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        scheduler = start_scheduler(factory, services) if settings.scheduler_enabled else None
        sweeper = asyncio.create_task(_sweep(visitors)) if visitors is not None else None
        yield
        if sweeper:
            sweeper.cancel()
        if scheduler:
            scheduler.shutdown(wait=False)
        engine.dispose()

    app = FastAPI(title="Ration Bolo", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.add_middleware(GZipMiddleware, minimum_size=500)

    app.add_middleware(CacheStatic)

    app.state.packs = packs
    app.state.services = services
    app.state.dealer_extras = dashboard_rows
    app.state.engine = engine
    app.state.sessionmaker = factory
    app.state.visitors = visitors

    @app.get("/health")
    def health() -> dict[str, object]:
        return {"status": "ok", "version": __version__, "build": build_info(settings.repo_url)}

    @app.get("/api/status")
    def status() -> dict[str, object]:
        result: dict[str, object] = app.state.services.status()
        result["build"] = build_info(settings.repo_url)
        result["packs"] = [
            {"state": p.state, "draft": p.is_draft, "missing_v3": p.missing_v3}
            for p in packs.values()
        ]
        return result

    @app.get("/audio/{audio_id}", include_in_schema=False)
    def audio(audio_id: str) -> FileResponse:
        """Reply audio (never caller audio) for <Play>, WhatsApp and the simulator."""
        stem, _, ext = audio_id.partition(".")
        fmt = ext or "wav"
        path = app.state.services.voice.path(stem, fmt)
        if path is None or not path.exists():
            raise HTTPException(404)
        return FileResponse(path, media_type="audio/ogg" if fmt == "ogg" else "audio/wav")

    @app.get("/api/metrics")
    def metrics(days: int = 7) -> dict[str, object]:
        with factory() as db:
            return compute_metrics(db, max(1, min(days, 90)))

    @app.get("/metrics", include_in_schema=False)
    def metrics_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "metrics.html")

    @app.get("/api/packs")
    def packs_list() -> list[dict[str, object]]:
        return [
            {
                "state": p.state,
                "name": p.name,
                "draft": p.is_draft,
                "languages": [
                    {"code": c, "name": lang["name"], "browser": lang["browser"]}
                    for c, lang in p.languages.items()
                ],
            }
            for p in sorted(packs.values(), key=lambda p: (p.is_draft, p.name))
        ]

    @app.get("/", include_in_schema=False)
    def index() -> RedirectResponse:
        return RedirectResponse("/simulator")

    @app.get("/simulator", include_in_schema=False)
    def simulator() -> FileResponse:
        return FileResponse(STATIC_DIR / "simulator.html")

    app.include_router(simulator_channel.router)
    app.include_router(dealer_channel.router)
    app.include_router(admin_module.router)
    app.include_router(public_channel.router)
    app.include_router(howitdecides.router)

    @app.get("/admin", include_in_schema=False)
    def admin_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "admin.html")

    app.include_router(voice_channel.router)
    app.include_router(whatsapp_channel.router)

    @app.get("/dealer", include_in_schema=False)
    def dealer_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "dealer.html")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app
