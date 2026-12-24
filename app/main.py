import asyncio
import hmac
import logging
import re
import time
import traceback
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import db, replay, service
from app.api import channels, chat, console, eval, guard
from app.config import ROOT, settings
from app.feed import Feed

WEB = ROOT / "web" / "dist"


class PrivateFormatter(logging.Formatter):
    """Last safety net: no phone number, pincode or API key reaches the logs."""

    PRIVATE = re.compile(
        r"(?<!\d)[+(]?\d(?:[ ().-]{0,2}\d){9,}(?!\d)|(?<!\d)\d{6}(?!\d)|\b(?:AIza|AQ\.|tms_)[\w.-]+"
    )

    def format(self, record: logging.LogRecord) -> str:
        return self.PRIVATE.sub("[masked]", super().format(record))

    def formatException(self, error) -> str:
        """Where it broke and what kind of error, but not its text: that can quote a customer."""
        kind, _, trace = error
        return "".join(traceback.format_tb(trace)) + kind.__name__


def set_up_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(PrivateFormatter("%(levelname)s %(name)s %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).handlers = []
        logging.getLogger(name).propagate = True
    logging.getLogger("uvicorn.access").disabled = True  # its lines hold chat links


@asynccontextmanager
async def lifespan(app: FastAPI):
    set_up_logging()
    if settings().public_url and settings().secret_key in ("", "dev-only-secret"):
        raise RuntimeError("Set SECRET_KEY before putting this on the internet")
    await db.connect(settings().database_url)
    app.state.service = service.create()
    app.state.feed = Feed(app.state.service)
    await app.state.service.start()
    await app.state.feed.start()
    app.state.service.spawn(replay.fill_empty_console(app.state.service, app.state.feed))
    app.state.service.spawn(stay_awake())
    yield
    await app.state.service.stop()
    await db.close()


async def stay_awake() -> None:
    """Render's free tier sleeps after 15 quiet minutes, which would stop our timers."""
    if not settings().public_url:
        return
    async with httpx.AsyncClient(timeout=20) as http:
        while True:
            await asyncio.sleep(10 * 60)
            try:
                await http.get(f"{settings().public_url.rstrip('/')}/healthz")
            except httpx.HTTPError:
                pass


app = FastAPI(title="NDR Rescue", lifespan=lifespan, docs_url="/api/docs", redoc_url=None)
app.add_middleware(guard.SmallBodies)
app.include_router(eval.router)
app.include_router(chat.router)
app.include_router(console.login)
app.include_router(console.router)
app.include_router(channels.router)


@app.exception_handler(RequestValidationError)
async def bad_input(request: Request, error: RequestValidationError) -> JSONResponse:
    """FastAPI's own version repeats the input, and that can be an API key."""
    detail = [{"field": str(e["loc"][-1]), "problem": e["msg"]} for e in error.errors()]
    return JSONResponse({"detail": detail}, 422)


@app.api_route("/healthz", methods=["GET", "HEAD"])
async def healthz() -> dict:
    """Is the process alive? Render asks every few seconds, so this leaves Neon asleep."""
    return {"ok": True}


@app.api_route("/readyz", methods=["GET", "HEAD"])
async def readyz(request: Request) -> JSONResponse:
    """Can it do its work? Wakes the database if it sleeps, which takes about a second."""
    guard.limit_calls(f"ready:{guard.caller(request)}", 60)
    started = time.monotonic()
    try:
        async with asyncio.timeout(10):
            await db.row("select 1 from conversations limit 1")
    except Exception as e:  # whatever it is, the answer is no
        logging.getLogger(__name__).warning("database not ready: %s", type(e).__name__)
        return JSONResponse({"ok": False, "database": "down"}, 503)
    ms = round((time.monotonic() - started) * 1000)
    return JSONResponse({"ok": True, "database": "up", "ms": ms})


@app.post("/webhooks/tms/{secret}", status_code=202)
async def tms_webhook(secret: str, request: Request) -> dict:
    """ndr.created events. The body is only a hint: we read the NDR from the TMS ourselves."""
    if not hmac.compare_digest(request.url.path.encode(), settings().webhook_path().encode()):
        raise HTTPException(404)
    guard.limit_calls("webhook", 120)
    try:
        payload = await request.json()
    except ValueError:
        raise HTTPException(400, "Expected JSON") from None
    request.app.state.service.spawn(request.app.state.feed.webhook(payload))
    return {"accepted": True}


if WEB.exists():
    app.mount("/assets", StaticFiles(directory=WEB / "assets"), name="assets")

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def page(path: str) -> FileResponse:
        file = (WEB / path).resolve()
        if path and file.is_file() and file.is_relative_to(WEB):
            return FileResponse(file)
        if path.startswith(("api/", "webhooks/")):
            return JSONResponse({"detail": "Not found"}, 404)
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})
