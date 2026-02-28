"""Very small SQL migration runner for vihi-ai-service."""

from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path
from typing import Any

import asyncpg

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"


def _connect_kwargs() -> dict[str, Any]:
    url = os.getenv("DATABASE_URL", "")
    if url:
        return {"dsn": url}
    host = os.getenv("DB_HOST", "localhost")
    port = os.getenv("DB_PORT", "5432")
    user = os.getenv("DB_USER", "vihi")
    password = os.getenv("DB_PASSWORD", "vihi123")
    db_name = os.getenv("DB_NAME", "vihi_ai")
    sslmode = os.getenv("DB_SSLMODE", "disable")
    return {
        "host": host,
        "port": int(port),
        "user": user,
        "password": password,
        "database": db_name,
        "ssl": sslmode not in {"disable", "false", "0", ""},
    }


async def _ensure_table(conn: asyncpg.Connection) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """
    )


async def migrate_up() -> None:
    conn = await asyncpg.connect(**_connect_kwargs())
    try:
        await _ensure_table(conn)
        files = sorted(MIGRATIONS_DIR.glob("*.up.sql"))
        for file in files:
            version = file.name.replace(".up.sql", "")
            applied = await conn.fetchval("SELECT 1 FROM schema_migrations WHERE version = $1", version)
            if applied:
                continue
            sql = file.read_text(encoding="utf-8")
            async with conn.transaction():
                await conn.execute(sql)
                await conn.execute("INSERT INTO schema_migrations(version) VALUES($1)", version)
            print(f"applied {version}")
    finally:
        await conn.close()


async def migrate_down() -> None:
    conn = await asyncpg.connect(**_connect_kwargs())
    try:
        await _ensure_table(conn)
        version = await conn.fetchval("SELECT version FROM schema_migrations ORDER BY applied_at DESC LIMIT 1")
        if not version:
            print("no migrations applied")
            return
        down_file = MIGRATIONS_DIR / f"{version}.down.sql"
        if not down_file.exists():
            raise RuntimeError(f"missing down migration file for {version}")
        sql = down_file.read_text(encoding="utf-8")
        async with conn.transaction():
            await conn.execute(sql)
            await conn.execute("DELETE FROM schema_migrations WHERE version = $1", version)
        print(f"rolled back {version}")
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["up", "down"])
    args = parser.parse_args()
    if args.command == "up":
        asyncio.run(migrate_up())
    else:
        asyncio.run(migrate_down())


if __name__ == "__main__":
    main()
