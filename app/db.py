"""Thin Postgres helpers over one async pool."""

from pathlib import Path

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

SCHEMA = Path(__file__).with_name("schema.sql")

_pool: AsyncConnectionPool | None = None


async def connect(url: str) -> None:
    global _pool
    # Neon suspends an idle database, so hold no idle connections and check before use.
    # Its pooler does not keep prepared statements between transactions.
    _pool = AsyncConnectionPool(
        url,
        min_size=0,
        max_size=8,
        max_idle=60,
        open=False,
        check=AsyncConnectionPool.check_connection,
        kwargs={"row_factory": dict_row, "autocommit": True, "prepare_threshold": None},
    )
    await _pool.open()
    async with _pool.connection() as conn:
        await conn.execute(SCHEMA.read_text())


async def close() -> None:
    if _pool:
        await _pool.close()


async def rows(sql: str, *args) -> list[dict]:
    async with _pool.connection() as conn:
        cur = await conn.execute(sql, [_adapt(a) for a in args])
        return await cur.fetchall() if cur.description else []


async def named(sql: str, args: dict) -> list[dict]:
    """Same as rows(), with %(name)s placeholders."""
    async with _pool.connection() as conn:
        return await (await conn.execute(sql, args)).fetchall()


async def row(sql: str, *args) -> dict | None:
    found = await rows(sql, *args)
    return found[0] if found else None


async def run(sql: str, *args) -> None:
    await rows(sql, *args)


def _adapt(value):
    return Jsonb(value) if isinstance(value, dict) else value
