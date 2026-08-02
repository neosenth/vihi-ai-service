"""Analysis job orchestration and NATS dispatch."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from nats.aio.client import Client as NATS
from nats.js.client import JetStreamContext

from app.config import Config
from app.repository.job_repository import JobRepository


class JobService:
    def __init__(self, cfg: Config, repo: JobRepository):
        self._cfg = cfg
        self._repo = repo
        self._nc: NATS | None = None
        self._js: JetStreamContext | None = None

    async def start(self) -> None:
        self._nc = NATS()
        nats_servers = [s.strip() for s in self._cfg.nats.servers.split(",") if s.strip()]
        await self._nc.connect(servers=nats_servers, token=self._cfg.nats.auth_token or None)
        self._js = self._nc.jetstream()

    async def stop(self) -> None:
        if self._nc and self._nc.is_connected:
            await self._nc.drain()
            await self._nc.close()

    async def submit_job(
        self,
        *,
        user_id: str,
        job_type: str,
        s3_bucket: str,
        s3_key: str,
        upload_session_id: str,
        client_request_id: str,
        force_rerun: bool,
        location_latitude: float,
        location_longitude: float,
    ) -> tuple[dict, bool]:
        normalized_latitude = None
        normalized_longitude = None
        if location_latitude != 0.0 or location_longitude != 0.0:
            normalized_latitude = location_latitude
            normalized_longitude = location_longitude
        rec, deduped = await self._repo.submit_job_atomic(
            user_id=user_id,
            job_type=job_type,
            s3_bucket=s3_bucket,
            s3_key=s3_key,
            upload_session_id=upload_session_id,
            client_request_id=client_request_id,
            force_rerun=force_rerun,
            location_latitude=normalized_latitude,
            location_longitude=normalized_longitude,
        )
        row = self._record_to_dict(rec)
        # If a previous submit inserted the row but failed before publishing to
        # NATS, retries will dedupe to a queued job. Re-publishing queued jobs is
        # safe because the worker claims them atomically with mark_processing().
        if not deduped or row["status"] == "queued":
            await self._publish_submitted(row)
        return row, deduped

    async def create_direct_post_job(
        self,
        *,
        user_id: str,
        job_type: str,
        client_request_id: str,
        force_rerun: bool,
        location_latitude: float,
        location_longitude: float,
        media_sha256: str,
        media_size_bytes: int,
        content_type: str,
    ) -> tuple[dict, bool]:
        normalized_latitude = None
        normalized_longitude = None
        if location_latitude != 0.0 or location_longitude != 0.0:
            normalized_latitude = location_latitude
            normalized_longitude = location_longitude
        rec, deduped = await self._repo.create_direct_post_job_atomic(
            user_id=user_id,
            job_type=job_type,
            client_request_id=client_request_id,
            force_rerun=force_rerun,
            location_latitude=normalized_latitude,
            location_longitude=normalized_longitude,
            media_sha256=media_sha256,
            media_size_bytes=media_size_bytes,
            content_type=content_type,
        )
        return self._record_to_dict(rec), deduped

    async def submit_selfie_liveness_job(
        self,
        *,
        attempt_id: str,
        user_id: str,
        s3_bucket: str,
        s3_key: str,
        video_sha256: str,
        liveness_mode: str,
        capture_profile_version: str,
        ml_kit_telemetry: dict[str, Any],
        client_capture_started_at: int,
        client_capture_completed_at: int,
        client_request_id: str,
        force_rerun: bool,
        location_latitude: float,
        location_longitude: float,
    ) -> tuple[dict, bool]:
        normalized_latitude = None
        normalized_longitude = None
        if location_latitude != 0.0 or location_longitude != 0.0:
            normalized_latitude = location_latitude
            normalized_longitude = location_longitude
        rec, deduped = await self._repo.submit_selfie_liveness_job_atomic(
            attempt_id=attempt_id,
            user_id=user_id,
            s3_bucket=s3_bucket,
            s3_key=s3_key,
            video_sha256=video_sha256,
            liveness_mode=liveness_mode,
            capture_profile_version=capture_profile_version,
            ml_kit_telemetry=ml_kit_telemetry,
            client_capture_started_at=client_capture_started_at,
            client_capture_completed_at=client_capture_completed_at,
            client_request_id=client_request_id,
            force_rerun=force_rerun,
            location_latitude=normalized_latitude,
            location_longitude=normalized_longitude,
        )
        row = self._record_to_dict(rec)
        if not deduped or row["status"] == "queued":
            await self._publish_submitted(row)
        return row, deduped

    async def submit_government_id_face_match_job(
        self,
        *,
        attempt_id: str,
        user_id: str,
        selfie_artifact_id: str,
        aadhaar_portrait_artifact_id: str,
        selfie_s3_bucket: str,
        selfie_s3_key: str,
        aadhaar_portrait_s3_bucket: str,
        aadhaar_portrait_s3_key: str,
        provider: str,
        min_similarity: float,
        metadata: dict[str, Any],
        client_request_id: str,
        force_rerun: bool,
    ) -> tuple[dict, bool]:
        rec, deduped = await self._repo.submit_government_id_face_match_job_atomic(
            attempt_id=attempt_id,
            user_id=user_id,
            selfie_artifact_id=selfie_artifact_id,
            aadhaar_portrait_artifact_id=aadhaar_portrait_artifact_id,
            selfie_s3_bucket=selfie_s3_bucket,
            selfie_s3_key=selfie_s3_key,
            aadhaar_portrait_s3_bucket=aadhaar_portrait_s3_bucket,
            aadhaar_portrait_s3_key=aadhaar_portrait_s3_key,
            provider=provider,
            min_similarity=min_similarity,
            metadata=metadata,
            client_request_id=client_request_id,
            force_rerun=force_rerun,
        )
        row = self._record_to_dict(rec)
        if not deduped or row["status"] == "queued":
            await self._publish_submitted(row)
        return row, deduped

    async def get_job(self, job_id: str) -> dict | None:
        row = await self._repo.get_job(job_id)
        if not row:
            return None
        return self._record_to_dict(row)

    async def list_jobs(
        self,
        user_id: str,
        job_type: str | None,
        status: str | None,
        page: int,
        page_size: int,
    ) -> tuple[list[dict], int]:
        if page <= 0:
            page = 1
        if page_size <= 0:
            page_size = 20
        offset = (page - 1) * page_size
        rows = await self._repo.list_jobs(user_id, job_type, status, page_size, offset)
        total = await self._repo.count_jobs(user_id, job_type, status)
        return [self._record_to_dict(r) for r in rows], total

    async def mark_succeeded(self, job_id: str, result_json: dict[str, Any]) -> dict | None:
        await self._repo.mark_succeeded(job_id, result_json)
        return await self.get_job(job_id)

    async def mark_failed(self, job_id: str, error_message: str) -> dict | None:
        await self._repo.mark_failed(job_id, error_message)
        return await self.get_job(job_id)

    async def mark_archive_stored(self, job_id: str, *, s3_bucket: str, s3_key: str) -> dict | None:
        await self._repo.mark_archive_stored(job_id, s3_bucket=s3_bucket, s3_key=s3_key)
        return await self.get_job(job_id)

    async def mark_archive_failed(self, job_id: str, error_message: str) -> dict | None:
        await self._repo.mark_archive_failed(job_id, error_message)
        return await self.get_job(job_id)

    async def publish_archive_repair_requested(self, row: dict) -> None:
        if not self._js:
            return
        await self._publish_event("ai.analysis.archive_repair_requested", row)

    async def _publish_submitted(self, row: dict) -> None:
        await self._publish_event("ai.analysis.submitted", row)

    async def _publish_event(self, event_type: str, data: dict) -> None:
        if not self._js:
            return
        event = {
            "specversion": "1.0",
            "type": event_type,
            "source": self._cfg.server.service_name,
            "id": str(uuid4()),
            "time": datetime.now(timezone.utc).isoformat(),
            "data": data,
        }
        payload = json.dumps(event).encode("utf-8")
        subject = self._cfg.nats.subject_ai_events
        last_err: Exception | None = None
        for attempt in range(1, 4):
            try:
                await asyncio.wait_for(self._js.publish(subject, payload), timeout=15.0)
                return
            except (asyncio.TimeoutError, Exception) as exc:
                last_err = exc
                if attempt < 3:
                    await asyncio.sleep(float(attempt))
        logging.getLogger(__name__).warning("NATS publish failed after 3 attempts: %s", last_err, exc_info=True)
        raise last_err

    @staticmethod
    def _record_to_dict(rec) -> dict:
        return {
            "id": str(rec["id"]),
            "user_id": rec["user_id"],
            "job_type": rec["job_type"],
            "status": rec["status"],
            "s3_bucket": rec["s3_bucket"] or "",
            "s3_key": rec["s3_key"] or "",
            "upload_session_id": rec["upload_session_id"] or "",
            "client_request_id": rec["client_request_id"] or "",
            "deduplicated": bool(rec["deduplicated"]),
            "error_message": rec["error_message"] or "",
            "archive_status": rec.get("archive_status") or "stored",
            "archive_error_message": rec.get("archive_error_message") or "",
            "media_sha256": rec.get("media_sha256") or "",
            "media_size_bytes": int(rec["media_size_bytes"]) if rec.get("media_size_bytes") is not None else 0,
            "content_type": rec.get("content_type") or "",
            "result_json": rec["result_json"],
            "attempt_id": rec.get("attempt_id") or "",
            "video_sha256": rec.get("video_sha256") or "",
            "liveness_mode": rec.get("liveness_mode") or "",
            "capture_profile_version": rec.get("capture_profile_version") or "",
            "ml_kit_telemetry_json": rec.get("ml_kit_telemetry_json") or {},
            "face_match_selfie_artifact_id": rec.get("face_match_selfie_artifact_id") or "",
            "face_match_aadhaar_portrait_artifact_id": rec.get("face_match_aadhaar_portrait_artifact_id") or "",
            "face_match_selfie_s3_bucket": rec.get("face_match_selfie_s3_bucket") or "",
            "face_match_selfie_s3_key": rec.get("face_match_selfie_s3_key") or "",
            "face_match_aadhaar_portrait_s3_bucket": rec.get("face_match_aadhaar_portrait_s3_bucket") or "",
            "face_match_aadhaar_portrait_s3_key": rec.get("face_match_aadhaar_portrait_s3_key") or "",
            "face_match_provider": rec.get("face_match_provider") or "",
            "face_match_min_similarity": float(rec["face_match_min_similarity"]) if rec.get("face_match_min_similarity") is not None else 0.0,
            "face_match_metadata_json": rec.get("face_match_metadata_json") or {},
            "face_match_similarity": float(rec["face_match_similarity"]) if rec.get("face_match_similarity") is not None else 0.0,
            "face_match_selfie_face_count": int(rec["face_match_selfie_face_count"]) if rec.get("face_match_selfie_face_count") is not None else 0,
            "face_match_aadhaar_face_count": int(rec["face_match_aadhaar_face_count"]) if rec.get("face_match_aadhaar_face_count") is not None else 0,
            "face_match_selfie_face_confidence": float(rec["face_match_selfie_face_confidence"]) if rec.get("face_match_selfie_face_confidence") is not None else 0.0,
            "face_match_aadhaar_face_confidence": float(rec["face_match_aadhaar_face_confidence"]) if rec.get("face_match_aadhaar_face_confidence") is not None else 0.0,
            "face_match_quality_filter": rec.get("face_match_quality_filter") or "",
            "face_match_failure_code": rec.get("face_match_failure_code") or "",
            "face_match_failure_reasons": rec.get("face_match_failure_reasons") or [],
            "face_match_provider_response_summary": rec.get("face_match_provider_response_summary") or {},
            "client_capture_started_at": int(rec["client_capture_started_at"].timestamp()) if rec.get("client_capture_started_at") else 0,
            "client_capture_completed_at": int(rec["client_capture_completed_at"].timestamp()) if rec.get("client_capture_completed_at") else 0,
            "location_latitude": float(rec["location_latitude"]) if rec.get("location_latitude") is not None else None,
            "location_longitude": float(rec["location_longitude"]) if rec.get("location_longitude") is not None else None,
            "created_at": int(rec["created_at"].timestamp()) if rec["created_at"] else 0,
            "updated_at": int(rec["updated_at"].timestamp()) if rec["updated_at"] else 0,
            "started_at": int(rec["started_at"].timestamp()) if rec["started_at"] else 0,
            "completed_at": int(rec["completed_at"].timestamp()) if rec["completed_at"] else 0,
        }
