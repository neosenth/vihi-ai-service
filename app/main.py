"""Main entry for vihi-ai-service."""

from __future__ import annotations

import asyncio
import logging

from ai.v1.ai_connect import AIServiceASGIApplication
from hypercorn.asyncio import serve
from hypercorn.config import Config as HypercornConfig
from starlette.applications import Starlette
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Mount, Route

from app.config import load_config
from app.handlers.ai_handler import AIHandler
from app.repository.gig_repository import GigRepository
from app.services.gig_service import GigService
from app.services.storage_service import StorageService


cfg = load_config()
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

repo = GigRepository(
    dsn=cfg.database.url,
    min_size=cfg.database.min_pool_size,
    max_size=cfg.database.max_pool_size,
)
storage = StorageService(cfg)
gigs = GigService(cfg, repo)
handler = AIHandler(cfg, storage, gigs)
connect_app = AIServiceASGIApplication(handler)


async def health(_: object) -> PlainTextResponse:
    return PlainTextResponse("OK", status_code=200)


async def ready(_: object) -> JSONResponse:
    checks = []
    status_code = 200
    try:
        await repo.ping()
        checks.append({"name": "database", "status": "ok"})
    except Exception as exc:
        checks.append({"name": "database", "status": "fail", "detail": str(exc)})
        status_code = 503
    body = {
        "status": "ok" if status_code == 200 else "fail",
        "checks": checks,
    }
    return JSONResponse(body, status_code=status_code)


app = Starlette(
    routes=[
        Route("/health", health, methods=["GET"]),
        Route("/ready", ready, methods=["GET"]),
        Mount("/", app=connect_app),
    ]
)


async def initialize() -> None:
    logger.info("Initializing vihi-ai-service")
    await repo.connect()
    await gigs.start()
    logger.info("vihi-ai-service initialized")


async def shutdown() -> None:
    await gigs.stop()
    await repo.close()


async def _main() -> None:
    await initialize()
    try:
        hc = HypercornConfig()
        hc.bind = [f"{cfg.server.host}:{cfg.server.port}"]
        await serve(app, hc)
    finally:
        await shutdown()


if __name__ == "__main__":
    asyncio.run(_main())
