"""Worker entrypoint for post media analysis jobs."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import boto3
from nats.aio.client import Client as NATS
from nats.aio.msg import Msg
from nats.errors import TimeoutError as NATSTimeoutError
from nats.js.client import JetStreamContext

from app.analysis_contract import JOB_TYPE_SELFIE_LIVENESS, normalize_job_type
from app.config import load_config
from app.gemini_analyzer import GeminiAnalyzer
from app.repository.job_repository import JobRepository


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


async def run() -> None:
    cfg = load_config(require_worker_dependencies=True)
    repo = JobRepository(
        dsn=cfg.database.url,
        min_size=1,
        max_size=max(2, cfg.worker.concurrency + 1),
    )
    analyzer = GeminiAnalyzer(cfg)
    await repo.connect()
    s3 = boto3.client(
        "s3",
        endpoint_url=cfg.s3.endpoint or None,
        region_name=cfg.s3.region,
        aws_access_key_id=cfg.s3.access_key_id,
        aws_secret_access_key=cfg.s3.secret_access_key,
    )

    nc = NATS()
    nats_servers = [s.strip() for s in cfg.nats.servers.split(",") if s.strip()]
    await nc.connect(servers=nats_servers, token=cfg.nats.auth_token)
    js = nc.jetstream()
    subscription = await js.pull_subscribe(cfg.nats.subject_ai_events, durable=cfg.nats.durable)
    logger.info("vihi-ai-worker runtime started from vihi-ai-service image")

    semaphore = asyncio.Semaphore(cfg.worker.concurrency)
    in_flight: set[asyncio.Task[None]] = set()

    def _on_task_done(task: asyncio.Task[None]) -> None:
        semaphore.release()
        in_flight.discard(task)
        try:
            err = task.exception()
        except asyncio.CancelledError:
            return
        if err:
            logger.error("Worker task failed", exc_info=(type(err), err, err.__traceback__))

    try:
        while True:
            await semaphore.acquire()
            try:
                messages = await subscription.fetch(batch=1, timeout=1.0)
            except NATSTimeoutError:
                semaphore.release()
                continue
            if not messages:
                semaphore.release()
                continue

            for msg in messages:
                task = asyncio.create_task(
                    _process_message(
                        msg=msg,
                        repo=repo,
                        js=js,
                        cfg=cfg,
                        s3=s3,
                        analyzer=analyzer,
                    )
                )
                in_flight.add(task)
                task.add_done_callback(_on_task_done)
    finally:
        if in_flight:
            await asyncio.gather(*in_flight, return_exceptions=True)
        if nc.is_connected:
            await nc.drain()
            await nc.close()
        await repo.close()


def _event(event_type: str, source: str, data: dict) -> dict:
    return {
        "specversion": "1.0",
        "type": event_type,
        "source": source,
        "id": str(uuid4()),
        "time": datetime.now(timezone.utc).isoformat(),
        "data": data,
    }


def _sanitize_error_message(exc: Exception, max_len: int = 500) -> str:
    msg = str(exc).strip()
    for sep in ("\n", "\r", "  File ", "Traceback", "  at "):
        if sep in msg:
            msg = msg.split(sep)[0].strip()
    return msg[:max_len] if len(msg) > max_len else msg


def _validate_s3_key(s3_key: str, job_type: str) -> None:
    if not s3_key or ".." in s3_key:
        raise ValueError("invalid s3_key")
    if job_type == JOB_TYPE_SELFIE_LIVENESS:
        parts = s3_key.split("/")
        if len(parts) < 6 or parts[0] != "verification" or parts[1] != "selfie":
            raise ValueError("invalid selfie liveness s3_key format")
        return
    type_segment = job_type.replace("_", "-")
    parts = s3_key.split("/")
    if (
        len(parts) < 7
        or parts[0] != "ai"
        or parts[1] != "post-media"
        or parts[2] != type_segment
        or parts[5] != "source"
    ):
        raise ValueError("invalid s3_key format")


def _is_cloud_event(event: dict) -> bool:
    required = {"specversion", "type", "source", "id", "time", "data"}
    return isinstance(event, dict) and required.issubset(event.keys()) and isinstance(event.get("data"), dict)


async def _process_message(
    *,
    msg: Msg,
    repo: JobRepository,
    js: JetStreamContext,
    cfg,
    s3,
    analyzer: GeminiAnalyzer,
) -> None:
    data: dict[str, Any] = {}
    should_ack = False
    progress_task = asyncio.create_task(_ack_progress_loop(msg, cfg.worker.ack_progress_interval_seconds))
    try:
        event = json.loads(msg.data.decode("utf-8"))
        if not _is_cloud_event(event):
            logger.warning("Skipping invalid CloudEvents envelope")
            should_ack = True
            return

        event_type = event.get("type")
        if event_type != "ai.analysis.submitted":
            logger.debug("Skipping non-submitted event type=%s", event_type)
            should_ack = True
            return

        data = event.get("data", {})
        job_id = data.get("id")
        job_type = normalize_job_type(data.get("job_type", ""))
        s3_key = data.get("s3_key", "")
        if not job_id:
            raise ValueError("missing job id in event data")
        _validate_s3_key(s3_key, job_type)

        status = await repo.mark_processing(job_id)
        if status is None:
            logger.warning("Analysis job %s not found, skipping", job_id)
            should_ack = True
            return
        if status != "processing":
            logger.info("Analysis job %s already %s, skipping duplicate delivery", job_id, status)
            should_ack = True
            return

        result = await _process_with_retry(s3=s3, analyzer=analyzer, data=data, job_type=job_type, max_attempts=3)
        await repo.mark_succeeded(job_id, result)
        await js.publish(
            cfg.nats.subject_ai_events,
            json.dumps(_event("ai.analysis.completed", cfg.server.service_name, {"job_id": job_id, "job_type": job_type})).encode("utf-8"),
        )
        should_ack = True
    except Exception as exc:
        job_id = data.get("id", "")
        job_type = str(data.get("job_type", ""))
        if job_id:
            await repo.mark_failed(job_id, _sanitize_error_message(exc))
        failed_event = _event(
            "ai.analysis.failed",
            cfg.server.service_name,
            {
                "job_id": job_id,
                "job_type": job_type,
                "error": _sanitize_error_message(exc),
                "error_type": exc.__class__.__name__,
                "retryable": False,
            },
        )
        payload = json.dumps(failed_event).encode("utf-8")
        await js.publish(cfg.nats.subject_ai_events, payload)
        await js.publish(cfg.nats.subject_ai_dlq, payload)
        should_ack = True
    finally:
        progress_task.cancel()
        await asyncio.gather(progress_task, return_exceptions=True)
        if should_ack:
            await msg.ack()


async def _ack_progress_loop(msg: Msg, interval_seconds: int) -> None:
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            await msg.in_progress()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to send NATS ack progress: %s", exc)


async def _process_with_retry(*, s3, analyzer: GeminiAnalyzer, data: dict, job_type: str, max_attempts: int) -> dict:
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return await _download_and_analyze(s3, analyzer, data, job_type)
        except ValueError:
            raise
        except Exception as exc:
            if _is_non_retryable_upstream_error(exc):
                raise
            last_exc = exc
            if attempt >= max_attempts:
                break
            await asyncio.sleep(2**attempt)
    assert last_exc is not None
    raise last_exc


def _is_non_retryable_upstream_error(exc: Exception) -> bool:
    status_code = getattr(exc, "code", None)
    return isinstance(status_code, int) and 400 <= status_code < 500 and status_code != 429


async def _download_and_analyze(s3, analyzer: GeminiAnalyzer, data: dict, job_type: str) -> dict:
    filename = data["s3_key"].split("/")[-1] or "video.mp4"
    suffix = os.path.splitext(filename)[1] or ".mp4"
    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(prefix="vihi-ai-analysis-", suffix=suffix, delete=False) as tmp:
            tmp_path = tmp.name
            await asyncio.to_thread(s3.download_fileobj, data["s3_bucket"], data["s3_key"], tmp)
        return await analyzer.analyze_file(
            tmp_path,
            filename,
            job_type=job_type,
            latitude=data.get("location_latitude"),
            longitude=data.get("location_longitude"),
            liveness_context=_liveness_context(data) if job_type == JOB_TYPE_SELFIE_LIVENESS else None,
        )
    finally:
        if tmp_path:
            try:
                os.remove(tmp_path)
            except OSError:
                logger.warning("Failed to remove temporary analysis file %s", tmp_path)


def _liveness_context(data: dict) -> dict:
    telemetry = data.get("ml_kit_telemetry_json") or {}
    if isinstance(telemetry, str):
        try:
            telemetry = json.loads(telemetry)
        except json.JSONDecodeError:
            telemetry = {}
    return {
        "attempt_id": data.get("attempt_id", ""),
        "video_sha256": data.get("video_sha256", ""),
        "challenge_sequence": data.get("challenge_sequence") or [],
        "challenge_nonce": data.get("challenge_nonce", ""),
        "challenge_expires_at": data.get("challenge_expires_at", 0),
        "prompt_timing_windows": data.get("prompt_timing_windows") or [],
        "ml_kit_telemetry": telemetry,
        "client_capture_started_at": data.get("client_capture_started_at", 0),
        "client_capture_completed_at": data.get("client_capture_completed_at", 0),
    }


if __name__ == "__main__":
    asyncio.run(run())
