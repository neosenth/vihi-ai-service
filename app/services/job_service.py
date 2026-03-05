"""Job orchestration and NATS dispatch for AI analysis."""

from __future__ import annotations

import json
from datetime import datetime, timezone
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
        await self._nc.connect(servers=nats_servers, token=self._cfg.nats.auth_token)
        self._js = self._nc.jetstream()

    async def stop(self) -> None:
        if self._nc and self._nc.is_connected:
            await self._nc.drain()
            await self._nc.close()

    async def submit_job(
        self,
        *,
        user_id: str,
        s3_bucket: str,
        s3_key: str,
        upload_session_id: str,
        client_request_id: str,
        force_rerun: bool,
        location_latitude: float,
        location_longitude: float,
    ) -> tuple[dict, bool]:
        existing = await self._repo.find_latest_by_source(user_id, s3_bucket, s3_key)
        if existing and not force_rerun:
            return self._record_to_dict(existing), True

        job_id = str(uuid4())
        row = {
            "id": job_id,
            "user_id": user_id,
            "status": "queued",
            "s3_bucket": s3_bucket,
            "s3_key": s3_key,
            "upload_session_id": upload_session_id,
            "client_request_id": client_request_id,
            "deduplicated": False,
            "force_rerun": force_rerun,
            "location_latitude": location_latitude if location_latitude is not None else None,
            "location_longitude": location_longitude if location_longitude is not None else None,
        }
        await self._repo.insert_job(row)
        await self._publish_submitted(row)
        inserted = await self._repo.get_job(job_id)
        return self._record_to_dict(inserted), False

    async def get_job(self, job_id: str) -> dict | None:
        row = await self._repo.get_job(job_id)
        if not row:
            return None
        return self._record_to_dict(row)

    async def list_jobs(self, user_id: str, status: str | None, page: int, page_size: int) -> tuple[list[dict], int]:
        if page <= 0:
            page = 1
        if page_size <= 0:
            page_size = 20
        offset = (page - 1) * page_size
        rows = await self._repo.list_jobs(user_id, status, page_size, offset)
        total = await self._repo.count_jobs(user_id, status)
        return [self._record_to_dict(r) for r in rows], total

    async def _publish_submitted(self, row: dict) -> None:
        if not self._js:
            return
        event = {
            "specversion": "1.0",
            "type": "ai.analysis.submitted",
            "source": self._cfg.server.service_name,
            "id": str(uuid4()),
            "time": datetime.now(timezone.utc).isoformat(),
            "data": row,
        }
        await self._js.publish(self._cfg.nats.subject_ai_events, json.dumps(event).encode("utf-8"))

    @staticmethod
    def _record_to_dict(rec) -> dict:
        return {
            "id": str(rec["id"]),
            "user_id": rec["user_id"],
            "status": rec["status"],
            "s3_bucket": rec["s3_bucket"],
            "s3_key": rec["s3_key"],
            "client_request_id": rec["client_request_id"] or "",
            "deduplicated": bool(rec["deduplicated"]),
            "error_message": rec["error_message"] or "",
            "result_json": rec["result_json"],
            "created_at": int(rec["created_at"].timestamp()) if rec["created_at"] else 0,
            "updated_at": int(rec["updated_at"].timestamp()) if rec["updated_at"] else 0,
            "started_at": int(rec["started_at"].timestamp()) if rec["started_at"] else 0,
            "completed_at": int(rec["completed_at"].timestamp()) if rec["completed_at"] else 0,
        }
