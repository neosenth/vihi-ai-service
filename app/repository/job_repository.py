"""Postgres persistence for AI jobs."""

from __future__ import annotations

import asyncpg
from typing import Any
from uuid import uuid4


class JobRepository:
    def __init__(self, dsn: str, min_size: int, max_size: int):
        self._dsn = dsn
        self._min_size = min_size
        self._max_size = max_size
        self._pool: asyncpg.Pool | None = None

    async def connect(self) -> None:
        self._pool = await asyncpg.create_pool(
            dsn=self._dsn,
            min_size=self._min_size,
            max_size=self._max_size,
        )

    async def close(self) -> None:
        if self._pool:
            await self._pool.close()

    async def ensure_schema(self) -> None:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ai_analysis_jobs (
                    id UUID PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    s3_bucket TEXT NOT NULL,
                    s3_key TEXT NOT NULL,
                    upload_session_id TEXT,
                    client_request_id TEXT,
                    deduplicated BOOLEAN NOT NULL DEFAULT FALSE,
                    force_rerun BOOLEAN NOT NULL DEFAULT FALSE,
                    location_latitude DOUBLE PRECISION,
                    location_longitude DOUBLE PRECISION,
                    error_message TEXT,
                    result_json JSONB,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    started_at TIMESTAMPTZ,
                    completed_at TIMESTAMPTZ
                );
                CREATE INDEX IF NOT EXISTS idx_ai_jobs_user_created ON ai_analysis_jobs(user_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_ai_jobs_status_created ON ai_analysis_jobs(status, created_at ASC);
                CREATE INDEX IF NOT EXISTS idx_ai_jobs_s3 ON ai_analysis_jobs(user_id, s3_bucket, s3_key, created_at DESC);
                """
            )

    async def insert_job(self, row: dict[str, Any]) -> None:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO ai_analysis_jobs(
                    id, user_id, status, s3_bucket, s3_key, upload_session_id, client_request_id,
                    deduplicated, force_rerun, location_latitude, location_longitude
                ) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)
                """,
                row["id"],
                row["user_id"],
                row["status"],
                row["s3_bucket"],
                row["s3_key"],
                row.get("upload_session_id"),
                row.get("client_request_id"),
                row.get("deduplicated", False),
                row.get("force_rerun", False),
                row.get("location_latitude"),
                row.get("location_longitude"),
            )

    async def get_job(self, job_id: str) -> asyncpg.Record | None:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            return await conn.fetchrow("SELECT * FROM ai_analysis_jobs WHERE id = $1", job_id)

    async def list_jobs(self, user_id: str, status: str | None, limit: int, offset: int) -> list[asyncpg.Record]:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            if status:
                return await conn.fetch(
                    """
                    SELECT * FROM ai_analysis_jobs
                    WHERE user_id = $1 AND status = $2
                    ORDER BY created_at DESC
                    LIMIT $3 OFFSET $4
                    """,
                    user_id,
                    status,
                    limit,
                    offset,
                )
            return await conn.fetch(
                """
                SELECT * FROM ai_analysis_jobs
                WHERE user_id = $1
                ORDER BY created_at DESC
                LIMIT $2 OFFSET $3
                """,
                user_id,
                limit,
                offset,
            )

    async def count_jobs(self, user_id: str, status: str | None) -> int:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            if status:
                row = await conn.fetchrow(
                    "SELECT COUNT(*) AS n FROM ai_analysis_jobs WHERE user_id = $1 AND status = $2",
                    user_id,
                    status,
                )
            else:
                row = await conn.fetchrow(
                    "SELECT COUNT(*) AS n FROM ai_analysis_jobs WHERE user_id = $1",
                    user_id,
                )
            return int(row["n"] if row else 0)

    async def find_latest_by_source(self, user_id: str, s3_bucket: str, s3_key: str) -> asyncpg.Record | None:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            return await conn.fetchrow(
                """
                SELECT * FROM ai_analysis_jobs
                WHERE user_id = $1 AND s3_bucket = $2 AND s3_key = $3
                ORDER BY created_at DESC
                LIMIT 1
                """,
                user_id,
                s3_bucket,
                s3_key,
            )

    async def submit_job_atomic(
        self,
        *,
        user_id: str,
        s3_bucket: str,
        s3_key: str,
        upload_session_id: str,
        client_request_id: str,
        force_rerun: bool,
        location_latitude: float | None,
        location_longitude: float | None,
    ) -> tuple[asyncpg.Record | None, bool]:
        """Run find_latest, insert, and get_job on a fresh connection (not from pool)
        to avoid asyncpg 'another operation is in progress' errors from connection reuse.
        Returns (existing_or_inserted_row, deduplicated).
        """
        conn = await asyncpg.connect(dsn=self._dsn)
        try:
            existing = await conn.fetchrow(
                """
                SELECT * FROM ai_analysis_jobs
                WHERE user_id = $1 AND s3_bucket = $2 AND s3_key = $3
                ORDER BY created_at DESC
                LIMIT 1
                """,
                user_id,
                s3_bucket,
                s3_key,
            )
            if existing and not force_rerun:
                return existing, True

            job_id = str(uuid4())
            await conn.execute(
                """
                INSERT INTO ai_analysis_jobs(
                    id, user_id, status, s3_bucket, s3_key, upload_session_id, client_request_id,
                    deduplicated, force_rerun, location_latitude, location_longitude
                ) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)
                """,
                job_id,
                user_id,
                "queued",
                s3_bucket,
                s3_key,
                upload_session_id,
                client_request_id,
                False,
                force_rerun,
                location_latitude,
                location_longitude,
            )
            inserted = await conn.fetchrow("SELECT * FROM ai_analysis_jobs WHERE id = $1", job_id)
            return inserted, False
        finally:
            await conn.close()

    async def mark_processing(self, job_id: str) -> None:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE ai_analysis_jobs
                SET status = 'processing', started_at = NOW(), updated_at = NOW()
                WHERE id = $1
                """,
                job_id,
            )

    async def mark_succeeded(self, job_id: str, result_json: dict[str, Any]) -> None:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE ai_analysis_jobs
                SET status = 'succeeded', result_json = $2::jsonb, completed_at = NOW(), updated_at = NOW()
                WHERE id = $1
                """,
                job_id,
                result_json,
            )

    async def mark_failed(self, job_id: str, error_message: str) -> None:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE ai_analysis_jobs
                SET status = 'failed', error_message = $2, completed_at = NOW(), updated_at = NOW()
                WHERE id = $1
                """,
                job_id,
                error_message,
            )
