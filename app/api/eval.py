"""Test hooks for the judges' scripted customers. Switched on with EVAL_ENABLED=1."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app import db
from app.config import settings
from app.tms import TmsRejected, TmsUnavailable

router = APIRouter(prefix="/api/eval")


class Start(BaseModel):
    awb: str = Field(min_length=1, max_length=64)
    tms_api_key: str = Field(min_length=1, max_length=256)


class Incoming(BaseModel):
    text: str = Field(max_length=4000)


def _check_enabled() -> None:
    if not settings().eval_enabled:
        raise HTTPException(404)


@router.post("/conversations")
async def start(body: Start, request: Request) -> dict:
    _check_enabled()
    service = request.app.state.service
    tenant = await service.tenant(body.tms_api_key.strip(), "eval")
    try:
        conversation = await service.open(tenant, body.awb.strip(), "eval")
    except TmsRejected as e:
        status = {"UNAUTHORIZED": 401, "NOT_FOUND": 404}.get(e.code, 502)
        raise HTTPException(status, f"TMS said {e.code}") from None
    except TmsUnavailable:
        raise HTTPException(503, "TMS is not answering") from None
    if not conversation:
        raise HTTPException(404, "No failed delivery for this AWB")
    if conversation["status"] == "opted_out":
        return {"conversation_id": conversation["id"], "messages": []}
    said = await db.rows(
        "select text from messages where conversation_id = %s and sender = 'agent' order by id",
        conversation["id"],
    )
    return {"conversation_id": conversation["id"], "messages": said}


@router.post("/conversations/{conversation_id}/messages")
async def message(conversation_id: str, body: Incoming, request: Request) -> dict:
    _check_enabled()
    service = request.app.state.service
    conversation = await service.load(conversation_id)
    if not conversation or conversation["source"] != "eval":
        raise HTTPException(404, "Unknown conversation")
    answer = await service.hear(conversation_id, body.text)
    return {"messages": [{"text": answer}] if answer else []}
