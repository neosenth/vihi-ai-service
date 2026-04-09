"""Gig orchestration and NATS dispatch for AI analysis."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from uuid import uuid4

from nats.aio.client import Client as NATS
from nats.js.client import JetStreamContext

from app.config import Config
from app.repository.gig_repository import GigRepository


class GigService:
    def __init__(self, cfg: Config, repo: GigRepository):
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

    async def submit_gig(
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
        normalized_latitude = None
        normalized_longitude = None
        if location_latitude != 0.0 or location_longitude != 0.0:
            normalized_latitude = location_latitude
            normalized_longitude = location_longitude
        rec, deduped = await self._repo.submit_gig_atomic(
            user_id=user_id,
            s3_bucket=s3_bucket,
            s3_key=s3_key,
            upload_session_id=upload_session_id,
            client_request_id=client_request_id,
            force_rerun=force_rerun,
            location_latitude=normalized_latitude,
            location_longitude=normalized_longitude,
        )
        row = self._record_to_dict(rec)
        if not deduped:
            await self._publish_submitted(row)
        return row, deduped

    async def get_gig(self, gig_id: str) -> dict | None:
        row = await self._repo.get_gig(gig_id)
        if not row:
            return None
        return self._record_to_dict(row)

    async def list_gigs(self, user_id: str, status: str | None, page: int, page_size: int) -> tuple[list[dict], int]:
        if page <= 0:
            page = 1
        if page_size <= 0:
            page_size = 20
        offset = (page - 1) * page_size
        rows = await self._repo.list_gigs(user_id, status, page_size, offset)
        total = await self._repo.count_gigs(user_id, status)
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
        payload = json.dumps(event).encode("utf-8")
        subject = self._cfg.nats.subject_ai_events
        last_err: Exception | None = None
        for attempt in range(1, 4):
            try:
                await asyncio.wait_for(
                    self._js.publish(subject, payload),
                    timeout=15.0,
                )
                return
            except (asyncio.TimeoutError, Exception) as e:
                last_err = e
                if attempt < 3:
                    await asyncio.sleep(1.0 * attempt)
        logging.getLogger(__name__).warning(
            "NATS publish failed after 3 attempts: %s", last_err, exc_info=True
        )
        raise last_err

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
            "location_latitude": float(rec["location_latitude"]) if rec.get("location_latitude") is not None else None,
            "location_longitude": float(rec["location_longitude"]) if rec.get("location_longitude") is not None else None,
            "created_at": int(rec["created_at"].timestamp()) if rec["created_at"] else 0,
            "updated_at": int(rec["updated_at"].timestamp()) if rec["updated_at"] else 0,
            "started_at": int(rec["started_at"].timestamp()) if rec["started_at"] else 0,
            "completed_at": int(rec["completed_at"].timestamp()) if rec["completed_at"] else 0,
        }
