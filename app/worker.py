"""Worker entrypoint for post media analysis jobs."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError
from nats.aio.client import Client as NATS
from nats.aio.msg import Msg
from nats.errors import TimeoutError as NATSTimeoutError
from nats.js.client import JetStreamContext

from app.analysis_contract import (
    JOB_TYPE_GOVERNMENT_ID_FACE_MATCH,
    JOB_TYPE_NORMAL_POST,
    JOB_TYPE_SELFIE_LIVENESS,
    normalize_job_type,
)
from app.config import load_config
from app.gemini_analyzer import GeminiAnalyzer
from app.rekognition_face_matcher import FaceMatchInput, RekognitionFaceMatcher
from app.repository.job_repository import JobRepository


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

# Bounded shutdown drain for in-flight analysis tasks (seconds).
DRAIN_SECONDS_ENV = "WORKER_SHUTDOWN_DRAIN_SECONDS"
DEFAULT_DRAIN_SECONDS = 25.0


def _shutdown_drain_seconds() -> float:
    raw = os.getenv(DRAIN_SECONDS_ENV, "").strip()
    if not raw:
        return DEFAULT_DRAIN_SECONDS
    try:
        value = float(raw)
    except ValueError:
        logger.warning("Invalid %s=%r; using default %ss", DRAIN_SECONDS_ENV, raw, DEFAULT_DRAIN_SECONDS)
        return DEFAULT_DRAIN_SECONDS
    if value < 0:
        logger.warning("Negative %s=%r; using default %ss", DRAIN_SECONDS_ENV, raw, DEFAULT_DRAIN_SECONDS)
        return DEFAULT_DRAIN_SECONDS
    return value


async def run() -> None:
    """Standalone worker entrypoint (`python -m app.worker` / WORKER_MODE=worker)."""
    cfg = load_config(require_worker_dependencies=True)
    runtime = await start_worker(cfg)
    try:
        await runtime.wait()
    finally:
        await runtime.stop()


@dataclass
class WorkerRuntime:
    """Handle to the running worker consumer loops; `stop()` drains and closes."""

    repo: JobRepository
    nc: NATS
    consume_task: asyncio.Task
    deletion_task: asyncio.Task
    in_flight: set[asyncio.Task]
    _stopped: bool = field(default=False, repr=False)

    async def wait(self) -> None:
        """Block until the main consume loop exits (raises on loop failure)."""
        await self.consume_task

    def add_fatal_callbacks(self, on_fatal: Callable[[str], None]) -> None:
        """Invoke ``on_fatal(loop_name)`` when a consumer loop terminates unexpectedly.

        Used by WORKER_MODE=inprocess: both consumer loops run forever, so any
        completion that is not part of a graceful ``stop()`` — an exception or
        a premature clean return — is fatal and must take the whole process
        down non-zero, matching the old separate worker Deployment (k8s
        crashloop + backoff) instead of degrading to server-only.
        """
        self.consume_task.add_done_callback(self._fatal_callback(on_fatal, "analysis-consumer"))
        self.deletion_task.add_done_callback(self._fatal_callback(on_fatal, "account-deletion-consumer"))

    def _fatal_callback(self, on_fatal: Callable[[str], None], loop_name: str) -> Callable[[asyncio.Task], None]:
        def _callback(task: asyncio.Task) -> None:
            if self._stopped or task.cancelled():
                return
            # The exception itself (if any) is logged by _log_background_task_failure.
            logger.critical(
                "Worker %s loop terminated unexpectedly; escalating to process shutdown",
                loop_name,
            )
            on_fatal(loop_name)

        return _callback

    async def stop(self) -> None:
        """Cancel consumer loops, drain in-flight work (bounded), then close NATS and DB."""
        if self._stopped:
            return
        self._stopped = True
        self.consume_task.cancel()
        self.deletion_task.cancel()
        await asyncio.gather(self.consume_task, self.deletion_task, return_exceptions=True)
        if self.in_flight:
            drain_seconds = _shutdown_drain_seconds()
            _, pending = await asyncio.wait(set(self.in_flight), timeout=drain_seconds)
            if pending:
                stranded = sorted(task.get_name() for task in pending)
                logger.error(
                    "Worker shutdown drain timed out after %ss; abandoning %d in-flight task(s)"
                    " (unacked, NATS will redeliver): %s",
                    drain_seconds,
                    len(pending),
                    ", ".join(stranded),
                )
                for task in pending:
                    task.cancel()
        if self.nc.is_connected:
            await self.nc.drain()
            await self.nc.close()
        await self.repo.close()


async def start_worker(cfg) -> WorkerRuntime:
    """Build worker dependencies and start the consumer loops as background tasks.

    Shared by the standalone worker entrypoint (`run`) and the in-process mode
    started from the API server (WORKER_MODE=inprocess).
    """
    repo = JobRepository(
        dsn=cfg.database.url,
        min_size=1,
        max_size=max(2, cfg.worker.concurrency + 1),
    )
    analyzer = GeminiAnalyzer(cfg)
    await repo.connect()
    nc = NATS()
    try:
        s3 = boto3.client(
            "s3",
            endpoint_url=cfg.s3.endpoint or None,
            region_name=cfg.s3.region,
            aws_access_key_id=cfg.s3.access_key_id,
            aws_secret_access_key=cfg.s3.secret_access_key,
        )
        rekognition = boto3.client(
            "rekognition",
            region_name=cfg.face_match.aws_region,
            aws_access_key_id=cfg.face_match.aws_access_key_id,
            aws_secret_access_key=cfg.face_match.aws_secret_access_key,
            config=BotoConfig(retries={"max_attempts": 3, "mode": "standard"}),
        )
        face_matcher = RekognitionFaceMatcher(
            rekognition,
            min_face_confidence=cfg.face_match.min_face_confidence,
            quality_filter=cfg.face_match.quality_filter,
        )

        nats_servers = [s.strip() for s in cfg.nats.servers.split(",") if s.strip()]
        await nc.connect(servers=nats_servers, token=cfg.nats.auth_token)
        js = nc.jetstream()
        subscription = await js.pull_subscribe(cfg.nats.subject_ai_events, durable=cfg.nats.durable)
    except Exception:
        if nc.is_connected:
            await nc.close()
        await repo.close()
        raise

    in_flight: set[asyncio.Task] = set()
    consume_task = asyncio.create_task(
        _consume_analysis_jobs(
            subscription=subscription,
            repo=repo,
            js=js,
            cfg=cfg,
            s3=s3,
            analyzer=analyzer,
            face_matcher=face_matcher,
            in_flight=in_flight,
        )
    )
    consume_task.add_done_callback(_log_background_task_failure)
    deletion_task = asyncio.create_task(_run_account_deletion_worker(repo=repo, js=js, cfg=cfg, s3=s3))
    deletion_task.add_done_callback(_log_background_task_failure)
    logger.info("vihi-ai-worker runtime started from vihi-ai-service image")
    return WorkerRuntime(
        repo=repo,
        nc=nc,
        consume_task=consume_task,
        deletion_task=deletion_task,
        in_flight=in_flight,
    )


async def start_in_process_worker(on_fatal: Callable[[str], None] | None = None) -> WorkerRuntime:
    """Start the worker loops inside the API server process (WORKER_MODE=inprocess).

    Worker-lane failures are fatal to the whole pod, exactly like the old
    separate worker Deployment:

    - A startup failure propagates to the caller, which must log and exit the
      process non-zero (k8s crashloop + backoff) — the server must NOT degrade
      to server-only.
    - ``on_fatal`` (when provided) is invoked with the loop name if either
      consumer loop later terminates unexpectedly; the caller uses it to run
      the graceful shutdown path and exit non-zero.
    """
    cfg = load_config(require_worker_dependencies=True)
    runtime = await start_worker(cfg)
    if on_fatal is not None:
        runtime.add_fatal_callbacks(on_fatal)
    return runtime


async def _consume_analysis_jobs(
    *,
    subscription,
    repo: JobRepository,
    js: JetStreamContext,
    cfg,
    s3,
    analyzer: GeminiAnalyzer,
    face_matcher: RekognitionFaceMatcher,
    in_flight: set[asyncio.Task],
) -> None:
    semaphore = asyncio.Semaphore(cfg.worker.concurrency)

    def _on_task_done(task: asyncio.Task) -> None:
        semaphore.release()
        in_flight.discard(task)
        try:
            err = task.exception()
        except asyncio.CancelledError:
            return
        if err:
            logger.error("Worker task failed", exc_info=(type(err), err, err.__traceback__))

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
                    face_matcher=face_matcher,
                ),
                # Renamed to "ai-analysis-job:<job_id>" once the message is
                # parsed, so a drain timeout can log stranded job IDs.
                name="ai-analysis-message",
            )
            in_flight.add(task)
            task.add_done_callback(_on_task_done)


def _log_background_task_failure(task: asyncio.Task[None]) -> None:
    if task.cancelled():
        return
    try:
        err = task.exception()
    except asyncio.CancelledError:
        return
    if err:
        logger.error("Background worker failed", exc_info=(type(err), err, err.__traceback__))


def _event(event_type: str, source: str, data: dict) -> dict:
    return {
        "specversion": "1.0",
        "type": event_type,
        "source": source,
        "id": str(uuid4()),
        "time": datetime.now(timezone.utc).isoformat(),
        "data": data,
    }


async def _run_account_deletion_worker(
    *,
    repo: JobRepository,
    js: JetStreamContext,
    cfg,
    s3,
) -> None:
    subscription = await js.pull_subscribe(
        cfg.nats.subject_user_events,
        durable=f"{cfg.nats.durable}-account-deletion",
    )
    logger.info("AI account deletion cleanup worker started")
    while True:
        try:
            messages = await subscription.fetch(batch=1, timeout=1.0)
        except NATSTimeoutError:
            continue
        for msg in messages:
            try:
                await _handle_account_deletion_message(msg=msg, repo=repo, js=js, cfg=cfg, s3=s3)
            except Exception as exc:  # noqa: BLE001 - worker must nack and retry unknown cleanup failures
                logger.exception("AI account deletion cleanup failed: %s", exc)
                await msg.nak()
                continue
            await msg.ack()


async def _handle_account_deletion_message(
    *,
    msg: Msg,
    repo: JobRepository,
    js: JetStreamContext,
    cfg,
    s3,
) -> None:
    event = json.loads(msg.data.decode("utf-8"))
    if not _is_cloud_event(event) or event.get("type") != "vihi.user.account_deletion.purge_requested":
        return
    data = event["data"]
    user_id = str(data.get("user_id", "")).strip()
    deletion_job_id = str(data.get("deletion_job_id", "")).strip()
    if not user_id or not deletion_job_id:
        raise ValueError("account deletion event missing user_id or deletion_job_id")

    objects = await repo.list_user_storage_objects(user_id)
    for obj in objects:
        await _delete_s3_object_if_present(s3, obj["bucket"], obj["key"])
    await repo.purge_user_data(user_id)
    await _publish_account_deletion_completed(js=js, cfg=cfg, user_id=user_id, deletion_job_id=deletion_job_id)


async def _delete_s3_object_if_present(s3, bucket: str, key: str) -> None:
    bucket = (bucket or "").strip()
    key = (key or "").strip()
    if not bucket or not key:
        return
    try:
        # boto3 is synchronous; keep the blocking network call off the event loop.
        await asyncio.to_thread(s3.delete_object, Bucket=bucket, Key=key)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in {"404", "NoSuchKey", "NotFound"}:
            return
        raise


async def _publish_account_deletion_completed(*, js: JetStreamContext, cfg, user_id: str, deletion_job_id: str) -> None:
    event = _event(
        "vihi.user.account_deletion.cleanup_completed",
        "/services/ai-service",
        {
            "event_id": str(uuid4()),
            "aggregate_key": f"account_deletion:{deletion_job_id}",
            "user_id": user_id,
            "deletion_job_id": deletion_job_id,
            "service_name": "ai",
            "completed_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    await js.publish(cfg.nats.subject_user_events, json.dumps(event).encode("utf-8"))


def _sanitize_error_message(exc: Exception, max_len: int = 500) -> str:
    msg = str(exc).strip()
    for sep in ("\n", "\r", "  File ", "Traceback", "  at "):
        if sep in msg:
            msg = msg.split(sep)[0].strip()
    return msg[:max_len] if len(msg) > max_len else msg


def _validate_s3_key(s3_key: str, job_type: str) -> None:
    if not s3_key or ".." in s3_key:
        raise ValueError("invalid s3_key")
    if job_type in {JOB_TYPE_SELFIE_LIVENESS, JOB_TYPE_GOVERNMENT_ID_FACE_MATCH}:
        parts = s3_key.split("/")
        if len(parts) < 6 or parts[0] != "verification" or parts[1] != "selfie":
            raise ValueError("invalid verification selfie s3_key format")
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
    face_matcher: RekognitionFaceMatcher,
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
        data = event.get("data", {})
        if event_type == "ai.analysis.archive_repair_requested":
            await _handle_archive_repair_requested(repo=repo, cfg=cfg, s3=s3, data=data)
            should_ack = True
            return

        if event_type != "ai.analysis.submitted":
            logger.debug("Skipping non-submitted event type=%s", event_type)
            should_ack = True
            return

        job_id = data.get("id")
        job_type = normalize_job_type(data.get("job_type", ""))
        s3_key = data.get("s3_key", "")
        if not job_id:
            raise ValueError("missing job id in event data")
        current = asyncio.current_task()
        if current is not None:
            current.set_name(f"ai-analysis-job:{job_id}")
        if job_type == JOB_TYPE_NORMAL_POST:
            logger.info("Skipping post media submitted event %s; direct inline analysis handles this path", job_id)
            should_ack = True
            return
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

        result = await _process_with_retry(
            s3=s3,
            analyzer=analyzer,
            face_matcher=face_matcher,
            cfg=cfg,
            data=data,
            job_type=job_type,
            max_attempts=3,
        )
        await repo.mark_succeeded(job_id, result)
        await js.publish(
            cfg.nats.subject_ai_events,
            json.dumps(
                _event(
                    "ai.analysis.completed",
                    cfg.server.service_name,
                    {
                        "job_id": job_id,
                        "job_type": job_type,
                        "result": result,
                    },
                )
            ).encode("utf-8"),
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


async def _handle_archive_repair_requested(*, repo: JobRepository, cfg, s3, data: dict) -> None:
    job_id = str(data.get("id") or "").strip()
    job_type = normalize_job_type(data.get("job_type", ""))
    bucket = str(data.get("s3_bucket") or "").strip()
    key = str(data.get("s3_key") or "").strip()
    if not job_id:
        raise ValueError("missing job id in archive repair event data")
    if job_type != JOB_TYPE_NORMAL_POST:
        raise ValueError("archive repair is only supported for post media jobs")
    if bucket != cfg.s3.media_bucket:
        raise ValueError("invalid archive repair bucket")
    _validate_s3_key(key, job_type)
    try:
        await asyncio.to_thread(s3.head_object, Bucket=bucket, Key=key)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in {"404", "NoSuchKey", "NotFound"}:
            await repo.mark_archive_failed(job_id, "archive object missing")
            return
        raise
    await repo.mark_archive_stored(job_id, s3_bucket=bucket, s3_key=key)


async def _ack_progress_loop(msg: Msg, interval_seconds: int) -> None:
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            await msg.in_progress()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to send NATS ack progress: %s", exc)


async def _process_with_retry(
    *,
    s3,
    analyzer: GeminiAnalyzer,
    face_matcher: RekognitionFaceMatcher,
    cfg,
    data: dict,
    job_type: str,
    max_attempts: int,
) -> dict:
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            if job_type == JOB_TYPE_GOVERNMENT_ID_FACE_MATCH:
                return await _download_and_match_faces(s3, face_matcher, cfg, data)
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


async def _download_and_match_faces(s3, face_matcher: RekognitionFaceMatcher, cfg, data: dict) -> dict:
    selfie_bucket = data.get("face_match_selfie_s3_bucket") or data.get("s3_bucket")
    selfie_key = data.get("face_match_selfie_s3_key") or data.get("s3_key")
    aadhaar_bucket = data.get("face_match_aadhaar_portrait_s3_bucket")
    aadhaar_key = data.get("face_match_aadhaar_portrait_s3_key")
    if not selfie_bucket or not selfie_key:
        raise ValueError("selfie artifact object location is required")
    if not aadhaar_bucket or not aadhaar_key:
        raise ValueError("Aadhaar portrait object location is required")
    if not str(selfie_key).startswith("verification/selfie/") or ".." in str(selfie_key):
        raise ValueError("invalid selfie artifact object key")
    if not str(aadhaar_key).startswith("verification/provider/digio/") or ".." in str(aadhaar_key):
        raise ValueError("invalid Aadhaar portrait object key")

    selfie_bytes = await _download_object_bytes(s3, selfie_bucket, selfie_key, cfg.face_match.max_image_bytes)
    aadhaar_bytes = await _download_object_bytes(s3, aadhaar_bucket, aadhaar_key, cfg.face_match.max_image_bytes)
    min_similarity = float(data.get("face_match_min_similarity") or cfg.face_match.min_similarity)
    return await asyncio.to_thread(
        face_matcher.compare,
        FaceMatchInput(
            selfie_bytes=selfie_bytes,
            aadhaar_portrait_bytes=aadhaar_bytes,
            min_similarity=min_similarity,
        ),
    )


async def _download_object_bytes(s3, bucket: str, key: str, max_bytes: int) -> bytes:
    def _read() -> bytes:
        obj = s3.get_object(Bucket=bucket, Key=key)
        body = obj["Body"]
        try:
            data = body.read(max_bytes + 1)
        finally:
            body.close()
        if len(data) > max_bytes:
            raise ValueError("face match image exceeds maximum size")
        return data

    return await asyncio.to_thread(_read)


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
        "liveness_mode": data.get("liveness_mode", ""),
        "capture_profile_version": data.get("capture_profile_version", ""),
        "ml_kit_telemetry": telemetry,
        "client_capture_started_at": data.get("client_capture_started_at", 0),
        "client_capture_completed_at": data.get("client_capture_completed_at", 0),
    }


if __name__ == "__main__":
    asyncio.run(run())
