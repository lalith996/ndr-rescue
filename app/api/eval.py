"""Test hooks for the judges' scripted customers. Switched on with EVAL_ENABLED=1."""

import hmac

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app import db
from app.api.guard import Code, Text, caller, limit_calls
from app.config import settings
from app.tms import LONGEST_WAIT, TmsRejected, TmsUnavailable, time_limit

router = APIRouter(prefix="/api/eval")


class Start(BaseModel):
    awb: Code = Field(max_length=64)
    tms_api_key: Code = Field(max_length=256)


class Incoming(BaseModel):
    text: Text = Field(max_length=4000)


def _check(request: Request, what: str, per_minute: int) -> None:
    if not settings().eval_enabled:
        raise HTTPException(404)
    limit_calls(f"eval {what}:{caller(request)}", per_minute)  # far above what a test run needs


def _seal(cid: str) -> str:
    """The desk shows the id of every chat, and anybody can sign in to the demo desk. So this hook
    hands out the id with a signature, and only who started a test can speak in it."""
    signed = hmac.new(settings().secret_key.encode(), f"test {cid}".encode(), "sha256")
    return f"{cid}.{signed.hexdigest()[:16]}"


def _opened(conversation_id: str) -> str | None:
    cid = conversation_id.split(".")[0]
    return cid if hmac.compare_digest(_seal(cid).encode(), conversation_id.encode()) else None


@router.post("/conversations")
async def start(body: Start, request: Request) -> dict:
    _check(request, "start", 240)
    service = request.app.state.service
    tenant = await service.tenant(body.tms_api_key, "eval")
    try:
        with time_limit(LONGEST_WAIT):
            conversation = await service.open(tenant, body.awb, "eval")
    except TmsRejected as e:
        if e.code == "UNAUTHORIZED":
            await service.forget_tenant(tenant)
        status = {"UNAUTHORIZED": 401, "NOT_FOUND": 404}.get(e.code, 502)
        raise HTTPException(status, f"TMS said {e.code}") from None
    except TmsUnavailable:
        raise HTTPException(503, "TMS is not answering", {"Retry-After": "60"}) from None
    if not conversation:
        raise HTTPException(404, "No failed delivery for this AWB")
    if conversation["status"] == "opted_out":
        return {"conversation_id": _seal(conversation["id"]), "messages": []}
    said = await db.rows(
        "select text from messages where conversation_id = %s and sender = 'agent' order by id",
        conversation["id"],
    )
    return {"conversation_id": _seal(conversation["id"]), "messages": said}


@router.post("/conversations/{conversation_id}/messages")
async def message(conversation_id: str, body: Incoming, request: Request) -> dict:
    _check(request, "message", 1200)
    service = request.app.state.service
    cid = _opened(conversation_id)
    if not cid or not await service.load(cid):
        raise HTTPException(404, "Unknown conversation")
    # Waits for the writes, so that whoever reads the shipment next sees the result.
    said = await service.hear_out(cid, body.text)
    return {"messages": [{"text": text} for text in said]}
