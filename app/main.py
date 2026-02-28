"""Main entry for vihi-ai-service."""

from __future__ import annotations

import asyncio
import logging

from ai.v1.ai_connect import AIServiceASGIApplication
from hypercorn.asyncio import serve
from hypercorn.config import Config as HypercornConfig
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Mount, Route

from app.config import load_config
from app.handlers.ai_handler import AIHandler
from app.repository.job_repository import JobRepository
from app.services.job_service import JobService
from app.services.storage_service import StorageService


cfg = load_config()
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

repo = JobRepository(
    dsn=cfg.database.url,
    min_size=cfg.database.min_pool_size,
    max_size=cfg.database.max_pool_size,
)
storage = StorageService(cfg)
jobs = JobService(cfg, repo)
handler = AIHandler(cfg, storage, jobs)
connect_app = AIServiceASGIApplication(handler)


async def health(_: object) -> PlainTextResponse:
    return PlainTextResponse("OK", status_code=200)


async def ready(_: object) -> PlainTextResponse:
    # If DB/Kafka startup failed, process would fail before serving.
    return PlainTextResponse("Ready", status_code=200)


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
    await jobs.start()
    logger.info("vihi-ai-service initialized")


async def shutdown() -> None:
    await jobs.stop()
    await repo.close()


if __name__ == "__main__":
    try:
        asyncio.run(initialize())
        hc = HypercornConfig()
        hc.bind = [f"{cfg.server.host}:{cfg.server.port}"]
        # Hypercorn supports h2c (HTTP/2 cleartext) on normal binds.
        asyncio.run(serve(app, hc))
    finally:
        asyncio.run(shutdown())
