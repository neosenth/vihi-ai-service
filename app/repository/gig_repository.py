"""Postgres persistence for AI gigs."""

from __future__ import annotations

import json
import asyncpg
from typing import Any
from uuid import uuid4


async def _init_connection(conn: asyncpg.Connection) -> None:
    """Register JSONB codec so result_json is returned as dict, not string."""
    await conn.set_type_codec(
        "jsonb",
        encoder=json.dumps,
        decoder=json.loads,
        schema="pg_catalog",
    )


class GigRepository:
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

    async def get_gig(self, gig_id: str) -> asyncpg.Record | None:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            return await conn.fetchrow("SELECT * FROM ai_analysis_gigs WHERE id = $1", gig_id)

    async def list_gigs(self, user_id: str, status: str | None, limit: int, offset: int) -> list[asyncpg.Record]:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            if status:
                return await conn.fetch(
                    """
                    SELECT * FROM ai_analysis_gigs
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
                SELECT * FROM ai_analysis_gigs
                WHERE user_id = $1
                ORDER BY created_at DESC
                LIMIT $2 OFFSET $3
                """,
                user_id,
                limit,
                offset,
            )

    async def count_gigs(self, user_id: str, status: str | None) -> int:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            if status:
                row = await conn.fetchrow(
                    "SELECT COUNT(*) AS n FROM ai_analysis_gigs WHERE user_id = $1 AND status = $2",
                    user_id,
                    status,
                )
            else:
                row = await conn.fetchrow(
                    "SELECT COUNT(*) AS n FROM ai_analysis_gigs WHERE user_id = $1",
                    user_id,
                )
            return int(row["n"] if row else 0)

    async def find_latest_by_source(self, user_id: str, s3_bucket: str, s3_key: str) -> asyncpg.Record | None:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            return await conn.fetchrow(
                """
                SELECT * FROM ai_analysis_gigs
                WHERE user_id = $1 AND s3_bucket = $2 AND s3_key = $3
                ORDER BY created_at DESC
                LIMIT 1
                """,
                user_id,
                s3_bucket,
                s3_key,
            )

    async def submit_gig_atomic(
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
        """Run find_latest, insert, and get_gig on a fresh connection (not from pool)
        to avoid asyncpg 'another operation is in progress' errors from connection reuse.
        Returns (existing_or_inserted_row, deduplicated).
        """
        conn = await asyncpg.connect(dsn=self._dsn)
        try:
            existing = await conn.fetchrow(
                """
                SELECT * FROM ai_analysis_gigs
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

            gig_id = str(uuid4())
            await conn.execute(
                """
                INSERT INTO ai_analysis_gigs(
                    id, user_id, status, s3_bucket, s3_key, upload_session_id, client_request_id,
                    deduplicated, force_rerun, location_latitude, location_longitude
                ) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)
                """,
                gig_id,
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
            inserted = await conn.fetchrow("SELECT * FROM ai_analysis_gigs WHERE id = $1", gig_id)
            return inserted, False
        finally:
            await conn.close()
