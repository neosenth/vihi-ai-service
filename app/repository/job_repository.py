"""Postgres persistence for post media analysis jobs."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import asyncpg


async def _init_connection(conn: asyncpg.Connection) -> None:
    await conn.set_type_codec(
        "jsonb",
        encoder=json.dumps,
        decoder=json.loads,
        schema="pg_catalog",
    )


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
            init=_init_connection,
        )

    async def close(self) -> None:
        if self._pool:
            await self._pool.close()

    async def ping(self) -> None:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            await conn.execute("SELECT 1")

    async def get_job(self, job_id: str) -> asyncpg.Record | None:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            return await conn.fetchrow("SELECT * FROM ai_analysis_jobs WHERE id = $1", job_id)

    async def list_jobs(
        self,
        user_id: str,
        job_type: str | None,
        status: str | None,
        limit: int,
        offset: int,
    ) -> list[asyncpg.Record]:
        assert self._pool is not None
        clauses = ["user_id = $1"]
        args: list[Any] = [user_id]
        if job_type:
            args.append(job_type)
            clauses.append(f"job_type = ${len(args)}")
        if status:
            args.append(status)
            clauses.append(f"status = ${len(args)}")
        args.extend([limit, offset])
        limit_pos = len(args) - 1
        offset_pos = len(args)
        query = f"""
            SELECT * FROM ai_analysis_jobs
            WHERE {' AND '.join(clauses)}
            ORDER BY created_at DESC
            LIMIT ${limit_pos} OFFSET ${offset_pos}
        """
        async with self._pool.acquire() as conn:
            return await conn.fetch(query, *args)

    async def count_jobs(self, user_id: str, job_type: str | None, status: str | None) -> int:
        assert self._pool is not None
        clauses = ["user_id = $1"]
        args: list[Any] = [user_id]
        if job_type:
            args.append(job_type)
            clauses.append(f"job_type = ${len(args)}")
        if status:
            args.append(status)
            clauses.append(f"status = ${len(args)}")
        query = f"SELECT COUNT(*) AS n FROM ai_analysis_jobs WHERE {' AND '.join(clauses)}"
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(query, *args)
            return int(row["n"] if row else 0)

    async def submit_job_atomic(
        self,
        *,
        user_id: str,
        job_type: str,
        s3_bucket: str,
        s3_key: str,
        upload_session_id: str,
        client_request_id: str,
        force_rerun: bool,
        location_latitude: float | None,
        location_longitude: float | None,
    ) -> tuple[asyncpg.Record, bool]:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                existing = await self._find_existing_for_submit(
                    conn,
                    user_id=user_id,
                    job_type=job_type,
                    s3_bucket=s3_bucket,
                    s3_key=s3_key,
                    client_request_id=client_request_id,
                )
                if existing and not force_rerun:
                    return existing, True

                job_id = str(uuid4())
                inserted = await conn.fetchrow(
                    """
                    INSERT INTO ai_analysis_jobs(
                        id, user_id, job_type, status, s3_bucket, s3_key, upload_session_id,
                        client_request_id, deduplicated, force_rerun, location_latitude, location_longitude
                    ) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)
                    RETURNING *
                    """,
                    job_id,
                    user_id,
                    job_type,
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
                assert inserted is not None
                return inserted, False

    async def submit_selfie_liveness_job_atomic(
        self,
        *,
        attempt_id: str,
        user_id: str,
        s3_bucket: str,
        s3_key: str,
        video_sha256: str,
        challenge_sequence: list[str],
        challenge_nonce: str,
        challenge_expires_at: int,
        prompt_timing_windows: list[dict[str, Any]],
        ml_kit_telemetry: dict[str, Any],
        client_capture_started_at: int,
        client_capture_completed_at: int,
        client_request_id: str,
        force_rerun: bool,
        location_latitude: float | None,
        location_longitude: float | None,
    ) -> tuple[asyncpg.Record, bool]:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                existing = await self._find_existing_selfie_liveness(
                    conn,
                    attempt_id=attempt_id,
                    user_id=user_id,
                    client_request_id=client_request_id,
                )
                if existing and not force_rerun:
                    return existing, True

                job_id = str(uuid4())
                inserted = await conn.fetchrow(
                    """
                    INSERT INTO ai_analysis_jobs(
                        id, user_id, job_type, status, s3_bucket, s3_key,
                        client_request_id, deduplicated, force_rerun,
                        location_latitude, location_longitude,
                        attempt_id, video_sha256, challenge_sequence,
                        challenge_nonce, challenge_expires_at, prompt_timing_windows,
                        ml_kit_telemetry_json, client_capture_started_at,
                        client_capture_completed_at
                    ) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14::jsonb,$15,$16,$17::jsonb,$18::jsonb,$19,$20)
                    RETURNING *
                    """,
                    job_id,
                    user_id,
                    "selfie_liveness",
                    "queued",
                    s3_bucket,
                    s3_key,
                    client_request_id,
                    False,
                    force_rerun,
                    location_latitude,
                    location_longitude,
                    attempt_id,
                    video_sha256,
                    challenge_sequence,
                    challenge_nonce,
                    _unix_to_datetime(challenge_expires_at),
                    prompt_timing_windows,
                    ml_kit_telemetry,
                    _unix_to_datetime(client_capture_started_at),
                    _unix_to_datetime(client_capture_completed_at),
                )
                assert inserted is not None
                return inserted, False

    async def _find_existing_for_submit(
        self,
        conn: asyncpg.Connection,
        *,
        user_id: str,
        job_type: str,
        s3_bucket: str,
        s3_key: str,
        client_request_id: str,
    ) -> asyncpg.Record | None:
        if client_request_id:
            existing = await conn.fetchrow(
                """
                SELECT * FROM ai_analysis_jobs
                WHERE user_id = $1 AND job_type = $2 AND client_request_id = $3
                ORDER BY created_at DESC
                LIMIT 1
                """,
                user_id,
                job_type,
                client_request_id,
            )
            if existing:
                return existing
        return await conn.fetchrow(
            """
            SELECT * FROM ai_analysis_jobs
            WHERE user_id = $1 AND job_type = $2 AND s3_bucket = $3 AND s3_key = $4
            ORDER BY created_at DESC
            LIMIT 1
            """,
            user_id,
            job_type,
            s3_bucket,
            s3_key,
        )

    async def _find_existing_selfie_liveness(
        self,
        conn: asyncpg.Connection,
        *,
        attempt_id: str,
        user_id: str,
        client_request_id: str,
    ) -> asyncpg.Record | None:
        if client_request_id:
            existing = await conn.fetchrow(
                """
                SELECT * FROM ai_analysis_jobs
                WHERE user_id = $1
                  AND job_type = 'selfie_liveness'
                  AND client_request_id = $2
                ORDER BY created_at DESC
                LIMIT 1
                """,
                user_id,
                client_request_id,
            )
            if existing:
                return existing
        if not attempt_id:
            return None
        return await conn.fetchrow(
            """
            SELECT * FROM ai_analysis_jobs
            WHERE user_id = $1
              AND job_type = 'selfie_liveness'
              AND attempt_id = $2
            ORDER BY created_at DESC
            LIMIT 1
            """,
            user_id,
            attempt_id,
        )

    async def mark_processing(self, job_id: str) -> str | None:
        """Mark a queued job as processing.

        Returns the new status, the existing terminal/in-flight status, or None if
        the job does not exist.
        """
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE ai_analysis_jobs
                SET status = 'processing',
                    started_at = COALESCE(started_at, NOW()),
                    updated_at = NOW()
                WHERE id = $1 AND status = 'queued'
                RETURNING status
                """,
                job_id,
            )
            if row:
                return str(row["status"])
            current = await conn.fetchrow("SELECT status FROM ai_analysis_jobs WHERE id = $1", job_id)
            return str(current["status"]) if current else None

    async def mark_succeeded(self, job_id: str, result_json: dict[str, Any]) -> None:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE ai_analysis_jobs
                SET status = 'succeeded',
                    result_json = $2::jsonb,
                    error_message = NULL,
                    completed_at = NOW(),
                    updated_at = NOW()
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
                SET status = 'failed',
                    error_message = $2,
                    completed_at = NOW(),
                    updated_at = NOW()
                WHERE id = $1
                """,
                job_id,
                error_message,
            )


def _unix_to_datetime(value: int) -> datetime | None:
    if not value:
        return None
    return datetime.fromtimestamp(value, tz=timezone.utc)
