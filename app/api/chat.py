"""What a customer's browser can reach: their own chat, and the public demo."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app import db, live
from app.api.guard import Text, caller, limit_calls
from app.tms import LONGEST_WAIT, TmsError, time_limit

router = APIRouter(prefix="/api")


class DemoStart(BaseModel):
    reason: Literal[
        "CUSTOMER_NOT_REACHABLE",
        "ADDRESS_ISSUE",
        "FUTURE_DELIVERY_REQUESTED",
        "CUSTOMER_REFUSED",
        "COD_NOT_READY",
    ]
    language: Literal["en", "hinglish", "hi", "ta"] = "en"
    lose_responses: bool = False


class Incoming(BaseModel):
    text: Text = Field(min_length=1, max_length=1000)


@router.post("/demo")
async def start_demo(body: DemoStart, request: Request) -> dict:
    """Create a fresh failed delivery in the TMS sandbox and open its chat."""
    limit_calls(f"demo:{caller(request)}", 6)
    service, feed = request.app.state.service, request.app.state.feed
    try:
        tms = await service.tms(feed.demo)
        ndr = await tms.create_test_ndr(body.reason, body.language, "Kavya Sharma")
        with time_limit(LONGEST_WAIT):
            conversation = await service.open(
                feed.demo, ndr["awb"], "demo", lose_responses=body.lose_responses
            )
    except TmsError:
        raise HTTPException(503, "The TMS sandbox is not answering. Please try again.") from None
    return {"id": conversation["id"]}


@router.get("/chat/{cid}")
async def read_chat(cid: str, request: Request) -> dict:
    c = await db.row(
        """select c.id, c.status, c.lang, c.source, n.brand, n.item, n.awb, n.cod_amount::int as amount
           from conversations c join ndrs n on n.id = c.ndr where c.id = %s""",
        cid,
    )
    if not c:
        raise HTTPException(404, "This chat does not exist")
    c["messages"] = await db.rows(
        "select id, sender, text, at from messages where conversation_id = %s order by id", cid
    )
    stopped = c["status"] == "opted_out"
    c["whatsapp"] = None if stopped else request.app.state.service.whatsapp.link(cid)
    return c


@router.post("/chat/{cid}/messages")
async def send(cid: str, body: Incoming, request: Request) -> dict:
    limit_calls(f"chat:{cid}", 30)
    service = request.app.state.service
    if not await service.load(cid):
        raise HTTPException(404, "This chat does not exist")
    return {"reply": await service.hear(cid, body.text)}


@router.get("/chat/{cid}/shipment")
async def demo_shipment(cid: str, request: Request) -> dict:
    """The TMS side of a demo chat: live state from the sandbox and every write we sent."""
    c = await db.row(
        """select c.source, n.tenant_id, n.awb from conversations c join ndrs n on n.id = c.ndr
           where c.id = %s""",
        cid,
    )
    if not c or c["source"] != "demo":
        raise HTTPException(404)
    limit_calls(f"shipment:{cid}", 12)
    try:
        shipment = await (await request.app.state.service.tms(c["tenant_id"])).shipment(c["awb"])
    except TmsError:
        raise HTTPException(503, "TMS is not answering") from None
    events = await db.rows(
        "select kind, detail, at from events where conversation_id = %s order by id", cid
    )
    return {"shipment": shipment, "events": events}


@router.get("/chat/{cid}/stream")
async def chat_stream(cid: str, request: Request) -> StreamingResponse:
    if not await request.app.state.service.load(cid):
        raise HTTPException(404, "This chat does not exist")
    return event_stream(live.chat(cid))


def event_stream(topic: str) -> StreamingResponse:
    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(live.stream(topic), media_type="text/event-stream", headers=headers)
