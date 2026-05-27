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

    async def list_user_storage_objects(self, user_id: str) -> list[dict[str, str]]:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT DISTINCT bucket, key
                FROM (
                    SELECT s3_bucket AS bucket, s3_key AS key
                    FROM ai_analysis_jobs
                    WHERE user_id = $1
                    UNION ALL
                    SELECT face_match_selfie_s3_bucket AS bucket, face_match_selfie_s3_key AS key
                    FROM ai_analysis_jobs
                    WHERE user_id = $1
                    UNION ALL
                    SELECT face_match_aadhaar_portrait_s3_bucket AS bucket, face_match_aadhaar_portrait_s3_key AS key
                    FROM ai_analysis_jobs
                    WHERE user_id = $1
                ) AS objects
                WHERE COALESCE(bucket, '') <> ''
                  AND COALESCE(key, '') <> ''
                """,
                user_id,
            )
        return [{"bucket": row["bucket"], "key": row["key"]} for row in rows]

    async def purge_user_data(self, user_id: str) -> None:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE ai_analysis_jobs
                SET status = 'cancelled',
                    s3_bucket = '',
                    s3_key = '',
                    upload_session_id = NULL,
                    client_request_id = NULL,
                    attempt_id = NULL,
                    video_sha256 = NULL,
                    liveness_mode = NULL,
                    capture_profile_version = NULL,
                    ml_kit_telemetry_json = NULL,
                    client_capture_started_at = NULL,
                    client_capture_completed_at = NULL,
                    location_latitude = NULL,
                    location_longitude = NULL,
                    face_match_selfie_artifact_id = NULL,
                    face_match_aadhaar_portrait_artifact_id = NULL,
                    face_match_selfie_s3_bucket = NULL,
                    face_match_selfie_s3_key = NULL,
                    face_match_aadhaar_portrait_s3_bucket = NULL,
                    face_match_aadhaar_portrait_s3_key = NULL,
                    face_match_provider = NULL,
                    face_match_min_similarity = NULL,
                    face_match_metadata_json = NULL,
                    face_match_similarity = NULL,
                    face_match_selfie_face_count = NULL,
                    face_match_aadhaar_face_count = NULL,
                    face_match_selfie_face_confidence = NULL,
                    face_match_aadhaar_face_confidence = NULL,
                    face_match_quality_filter = NULL,
                    face_match_failure_code = NULL,
                    face_match_failure_reasons = NULL,
                    face_match_provider_response_summary = NULL,
                    error_message = 'account deleted',
                    result_json = NULL,
                    updated_at = NOW(),
                    completed_at = COALESCE(completed_at, NOW())
                WHERE user_id = $1
                """,
                user_id,
            )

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

    async def create_direct_post_job_atomic(
        self,
        *,
        user_id: str,
        job_type: str,
        client_request_id: str,
        force_rerun: bool,
        location_latitude: float | None,
        location_longitude: float | None,
        media_sha256: str,
        media_size_bytes: int,
        content_type: str,
    ) -> tuple[asyncpg.Record, bool]:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                if client_request_id and not force_rerun:
                    existing = await conn.fetchrow(
                        """
                        SELECT * FROM ai_analysis_jobs
                        WHERE user_id = $1
                          AND job_type = $2
                          AND client_request_id = $3
                        ORDER BY created_at DESC
                        LIMIT 1
                        """,
                        user_id,
                        job_type,
                        client_request_id,
                    )
                    if existing:
                        return existing, True

                job_id = str(uuid4())
                inserted = await conn.fetchrow(
                    """
                    INSERT INTO ai_analysis_jobs(
                        id, user_id, job_type, status, s3_bucket, s3_key,
                        upload_session_id, client_request_id, deduplicated,
                        force_rerun, location_latitude, location_longitude,
                        archive_status, archive_error_message, media_sha256,
                        media_size_bytes, content_type, started_at
                    ) VALUES($1,$2,$3,$4,NULL,NULL,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,NOW())
                    RETURNING *
                    """,
                    job_id,
                    user_id,
                    job_type,
                    "processing",
                    "",
                    client_request_id,
                    False,
                    force_rerun,
                    location_latitude,
                    location_longitude,
                    "pending",
                    "",
                    media_sha256,
                    media_size_bytes,
                    content_type,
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
        liveness_mode: str,
        capture_profile_version: str,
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
                        attempt_id, video_sha256, liveness_mode,
                        capture_profile_version,
                        ml_kit_telemetry_json, client_capture_started_at,
                        client_capture_completed_at
                    ) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16::jsonb,$17,$18)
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
                    liveness_mode,
                    capture_profile_version,
                    ml_kit_telemetry,
                    _unix_to_datetime(client_capture_started_at),
                    _unix_to_datetime(client_capture_completed_at),
                )
                assert inserted is not None
                return inserted, False

    async def submit_government_id_face_match_job_atomic(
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
    ) -> tuple[asyncpg.Record, bool]:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                existing = await self._find_existing_government_id_face_match(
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
                        attempt_id,
                        face_match_selfie_artifact_id,
                        face_match_aadhaar_portrait_artifact_id,
                        face_match_selfie_s3_bucket,
                        face_match_selfie_s3_key,
                        face_match_aadhaar_portrait_s3_bucket,
                        face_match_aadhaar_portrait_s3_key,
                        face_match_provider,
                        face_match_min_similarity,
                        face_match_metadata_json
                    ) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19::jsonb)
                    RETURNING *
                    """,
                    job_id,
                    user_id,
                    "government_id_face_match",
                    "queued",
                    selfie_s3_bucket,
                    selfie_s3_key,
                    client_request_id,
                    False,
                    force_rerun,
                    attempt_id,
                    selfie_artifact_id,
                    aadhaar_portrait_artifact_id,
                    selfie_s3_bucket,
                    selfie_s3_key,
                    aadhaar_portrait_s3_bucket,
                    aadhaar_portrait_s3_key,
                    provider,
                    min_similarity,
                    metadata,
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

    async def _find_existing_government_id_face_match(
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
                  AND job_type = 'government_id_face_match'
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
              AND job_type = 'government_id_face_match'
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
                    face_match_similarity = CASE
                        WHEN $2::jsonb ? 'similarity' THEN ($2::jsonb->>'similarity')::DOUBLE PRECISION
                        ELSE face_match_similarity
                    END,
                    face_match_selfie_face_count = CASE
                        WHEN $2::jsonb ? 'selfie_face_count' THEN ($2::jsonb->>'selfie_face_count')::INTEGER
                        ELSE face_match_selfie_face_count
                    END,
                    face_match_aadhaar_face_count = CASE
                        WHEN $2::jsonb ? 'aadhaar_face_count' THEN ($2::jsonb->>'aadhaar_face_count')::INTEGER
                        ELSE face_match_aadhaar_face_count
                    END,
                    face_match_selfie_face_confidence = CASE
                        WHEN $2::jsonb ? 'selfie_face_confidence' THEN ($2::jsonb->>'selfie_face_confidence')::DOUBLE PRECISION
                        ELSE face_match_selfie_face_confidence
                    END,
                    face_match_aadhaar_face_confidence = CASE
                        WHEN $2::jsonb ? 'aadhaar_face_confidence' THEN ($2::jsonb->>'aadhaar_face_confidence')::DOUBLE PRECISION
                        ELSE face_match_aadhaar_face_confidence
                    END,
                    face_match_quality_filter = CASE
                        WHEN $2::jsonb ? 'quality_filter' THEN $2::jsonb->>'quality_filter'
                        ELSE face_match_quality_filter
                    END,
                    face_match_failure_code = CASE
                        WHEN $2::jsonb ? 'failure_code' THEN $2::jsonb->>'failure_code'
                        ELSE face_match_failure_code
                    END,
                    face_match_failure_reasons = CASE
                        WHEN $2::jsonb ? 'failure_reasons' THEN $2::jsonb->'failure_reasons'
                        ELSE face_match_failure_reasons
                    END,
                    face_match_provider_response_summary = CASE
                        WHEN $2::jsonb ? 'provider_response_summary' THEN $2::jsonb->'provider_response_summary'
                        ELSE face_match_provider_response_summary
                    END,
                    error_message = NULL,
                    completed_at = NOW(),
                    updated_at = NOW()
                WHERE id = $1
                """,
                job_id,
                result_json,
            )

    async def mark_archive_stored(self, job_id: str, *, s3_bucket: str, s3_key: str) -> None:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE ai_analysis_jobs
                SET archive_status = 'stored',
                    archive_error_message = '',
                    s3_bucket = $2,
                    s3_key = $3,
                    updated_at = NOW()
                WHERE id = $1
                """,
                job_id,
                s3_bucket,
                s3_key,
            )

    async def mark_archive_failed(self, job_id: str, error_message: str) -> None:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE ai_analysis_jobs
                SET archive_status = 'failed',
                    archive_error_message = $2,
                    updated_at = NOW()
                WHERE id = $1
                """,
                job_id,
                error_message,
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
