"""What every public route needs: who is calling, how often, and text we can safely store."""

import os
import re
import time
from collections import defaultdict, deque
from typing import Annotated

from fastapi import HTTPException, Request
from pydantic import AfterValidator, BeforeValidator, StringConstraints

_recent: dict[str, deque] = defaultdict(deque)


def limit_calls(key: str, per_minute: int) -> None:
    """Small in-memory limit so the public pages cannot be used to flood the TMS."""
    calls, now = _recent[key], time.monotonic()
    while calls and calls[0] < now - 60:
        calls.popleft()
    if len(calls) >= per_minute:
        raise HTTPException(429, "Too many requests. Please wait a minute.")
    calls.append(now)
    if len(_recent) > 5000:
        for old in [k for k, v in _recent.items() if not v or v[-1] < now - 60]:
            del _recent[old]


def caller(request: Request) -> str:
    """The visitor's address. On Render, Cloudflare sets this header and overwrites whatever
    the visitor sent. X-Forwarded-For cannot be used: its first entry can be made up."""
    if os.environ.get("RENDER") and (ip := request.headers.get("cf-connecting-ip")):
        return ip
    return request.client.host if request.client else "?"


def _storable(value):
    # Postgres cannot store NUL, and half an emoji cannot be encoded at all.
    return re.sub("[\x00\ud800-\udfff]", "", value) if isinstance(value, str) else value


def _printable(value: str) -> str:
    if not re.fullmatch(r"[\x21-\x7e]+", value):
        raise ValueError("only plain letters, digits and signs")
    return value


Text = Annotated[str, BeforeValidator(_storable), StringConstraints(strip_whitespace=True)]
Code = Annotated[Text, AfterValidator(_printable)]  # an AWB or an API key
