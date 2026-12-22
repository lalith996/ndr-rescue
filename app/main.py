import asyncio
import logging
import re
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import db, replay, service
from app.api import chat, console, eval
from app.config import ROOT, settings
from app.feed import Feed

WEB = ROOT / "web" / "dist"


class MaskPrivateData(logging.Filter):
    """Last safety net: no phone number, pincode or API key reaches the logs."""

    PATTERN = re.compile(r"(?<!\d)(?:\+?91[ -]?)?\d{6}(?:\d{4})?(?!\d)|\b(?:AIza|AQ\.|tms_)[\w.-]+")

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self.PATTERN.sub("[masked]", record.getMessage())
        record.args = ()
        return True


def set_up_logging() -> None:
    handler = logging.StreamHandler()
    handler.addFilter(MaskPrivateData())
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s %(name)s %(message)s",
        handlers=[handler],
        force=True,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    set_up_logging()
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
app.include_router(eval.router)
app.include_router(chat.router)
app.include_router(console.login)
app.include_router(console.router)


@app.api_route("/healthz", methods=["GET", "HEAD"])
async def healthz() -> dict:
    return {"ok": True}  # does not touch the database, so Neon can sleep


@app.post("/webhooks/tms", status_code=202)
async def tms_webhook(request: Request) -> dict:
    """ndr.created events. The body is only a hint: we read the NDR from the TMS ourselves."""
    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse({"detail": "Expected JSON"}, 400)
    chat.limit_calls("webhook", 120)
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
