"""Thin Postgres helpers over one async pool."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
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


# The open transaction of the current task, and what to do once it has been committed.
_current: ContextVar[tuple | None] = ContextVar("transaction", default=None)


@asynccontextmanager
async def transaction() -> AsyncIterator[None]:
    """Everything inside happens or nothing does. Start no tasks inside: they would inherit it."""
    if _current.get():
        yield  # already in one
        return
    afterwards: list[Callable] = []
    async with _pool.connection() as conn, conn.transaction():
        token = _current.set((conn, afterwards))
        try:
            yield
        finally:
            _current.reset(token)
    for call in afterwards:
        call()


def on_commit(call: Callable) -> None:
    """Tell the browsers only what is really stored."""
    if current := _current.get():
        current[1].append(call)
    else:
        call()


@asynccontextmanager
async def _connection() -> AsyncIterator:
    if current := _current.get():
        yield current[0]
    else:
        async with _pool.connection() as conn:
            yield conn


async def rows(sql: str, *args) -> list[dict]:
    async with _connection() as conn:
        cur = await conn.execute(sql, [_adapt(a) for a in args])
        return await cur.fetchall() if cur.description else []


async def named(sql: str, args: dict) -> list[dict]:
    """Same as rows(), with %(name)s placeholders."""
    async with _connection() as conn:
        return await (await conn.execute(sql, args)).fetchall()


async def row(sql: str, *args) -> dict | None:
    found = await rows(sql, *args)
    return found[0] if found else None


async def run(sql: str, *args) -> None:
    await rows(sql, *args)


def _adapt(value):
    return Jsonb(value) if isinstance(value, dict) else value
