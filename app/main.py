"""Main entry for vihi-ai-service."""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
from collections.abc import Callable

from ai.v1.ai_connect import AIServiceASGIApplication, InternalAIServiceASGIApplication
from hypercorn.asyncio import serve
from hypercorn.config import Config as HypercornConfig
from starlette.applications import Starlette
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Mount, Route

from app import worker
from app.config import load_config
from app.handlers.ai_handler import AIHandler
from app.inline_preview_limiter import InlinePreviewConcurrencyLimiter
from app.handlers.internal_ai_handler import InternalAIHandler
from app.repository.job_repository import JobRepository
from app.services.job_service import JobService
from app.services.storage_service import StorageService
from app.worker_mode import resolve_worker_mode, should_run_server, should_run_worker_in_process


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

# In-process worker runtime (WORKER_MODE=inprocess); None when server-only.
worker_runtime: worker.WorkerRuntime | None = None


class ConnectAppMux:
    async def __call__(self, scope, receive, send):
        path = str(scope.get("path", ""))
        if path.startswith("/ai.v1.InternalAIService/"):
            await internal_connect_app(scope, receive, send)
            return
        await connect_app(scope, receive, send)


async def health(_: object) -> PlainTextResponse:
    # Worker-lane failures never linger behind a green /health: in inprocess
    # mode a worker startup failure or consumer-loop death terminates the whole
    # process non-zero (see _main), so k8s restarts the pod with backoff,
    # exactly like the old separate worker Deployment.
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


async def initialize(on_worker_fatal: Callable[[str], None] | None = None) -> None:
    global worker_runtime
    mode = resolve_worker_mode()
    logger.info("Initializing vihi-ai-service (worker_mode=%s)", mode)
    await repo.connect()
    await jobs.start()
    if should_run_worker_in_process(mode):
        # Fatal on failure: the exception propagates so _main exits non-zero
        # (k8s crashloop + backoff, like the old separate worker Deployment)
        # instead of degrading to server-only.
        worker_runtime = await worker.start_in_process_worker(on_fatal=on_worker_fatal)
    logger.info(
        "vihi-ai-service initialized (worker_mode=%s, in_process_worker=%s)",
        mode,
        worker_runtime is not None,
    )


async def shutdown() -> None:
    global worker_runtime
    if worker_runtime is not None:
        await worker_runtime.stop()
        worker_runtime = None
    await jobs.stop()
    await repo.close()


async def _main() -> int:
    mode = resolve_worker_mode()
    if not should_run_server(mode):
        # WORKER_MODE=worker: rollback path, behave exactly like `python -m app.worker`.
        await worker.run()
        return 0

    shutdown_event = asyncio.Event()
    exit_code = 0

    def _on_worker_fatal(loop_name: str) -> None:
        nonlocal exit_code
        exit_code = 1
        logger.critical(
            "In-process worker loop %s died; shutting down API server and exiting non-zero",
            loop_name,
        )
        shutdown_event.set()

    try:
        await initialize(on_worker_fatal=_on_worker_fatal)
    except Exception:
        logger.exception("vihi-ai-service failed to initialize; exiting non-zero")
        try:
            await shutdown()
        except Exception:
            logger.exception("Cleanup after failed initialization also failed")
        return 1

    # We own the shutdown trigger (instead of hypercorn's built-in signal
    # handling) so a fatal worker-loop death can stop the server gracefully too.
    loop = asyncio.get_running_loop()
    handled_signals: list[signal.Signals] = []
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, shutdown_event.set)
            handled_signals.append(sig)
        except (NotImplementedError, RuntimeError):  # pragma: no cover - non-POSIX
            pass
    try:
        hc = HypercornConfig()
        hc.bind = [f"{cfg.server.host}:{cfg.server.port}"]
        await serve(app, hc, shutdown_trigger=shutdown_event.wait)
    finally:
        for sig in handled_signals:
            loop.remove_signal_handler(sig)
        await shutdown()
    return exit_code


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
