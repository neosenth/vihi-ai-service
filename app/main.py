"""Main entry for vihi-ai-service."""

from __future__ import annotations

import asyncio
import logging

from ai.v1.ai_connect import AIServiceASGIApplication, InternalAIServiceASGIApplication
from hypercorn.asyncio import serve
from hypercorn.config import Config as HypercornConfig
from starlette.applications import Starlette
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Mount, Route

from app.config import load_config
from app.handlers.ai_handler import AIHandler
from app.inline_preview_limiter import InlinePreviewConcurrencyLimiter
from app.handlers.internal_ai_handler import InternalAIHandler
from app.repository.job_repository import JobRepository
from app.services.job_service import JobService
from app.services.storage_service import StorageService


cfg = load_config(require_worker_dependencies=False)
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
internal_handler = InternalAIHandler(cfg, jobs)
connect_app = AIServiceASGIApplication(handler)
internal_connect_app = InternalAIServiceASGIApplication(internal_handler)


class ConnectAppMux:
    async def __call__(self, scope, receive, send):
        path = str(scope.get("path", ""))
        if path.startswith("/ai.v1.InternalAIService/"):
            await internal_connect_app(scope, receive, send)
            return
        await connect_app(scope, receive, send)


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
        Mount(
            "/",
            app=InlinePreviewConcurrencyLimiter(
                ConnectAppMux(),
                max_in_flight=cfg.service.inline_analysis_max_in_flight_per_pod,
                max_body_bytes=cfg.service.inline_preview_max_bytes + 1024 * 1024,
            ),
        ),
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
