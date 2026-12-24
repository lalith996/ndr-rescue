"""Everything the NDR desk's screen needs. All routes need the desk login."""

import hmac
from datetime import date as Date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from itsdangerous import BadSignature, URLSafeTimedSerializer
from pydantic import BaseModel, Field

from app import db, live, metrics
from app.agent import replies
from app.agent.slots import SLOTS, problem
from app.api.chat import event_stream
from app.api.guard import Text, caller, limit_calls
from app.config import settings
from app.tms import TmsError

COOKIE, WEEK = "desk", 7 * 24 * 3600


def _signer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(settings().secret_key, salt="desk-login")


def signed_in(request: Request) -> str:
    try:
        return _signer().loads(request.cookies.get(COOKIE, ""), max_age=WEEK)
    except BadSignature:
        raise HTTPException(401, "Please sign in") from None


User = Annotated[str, Depends(signed_in)]
login = APIRouter(prefix="/api")
router = APIRouter(prefix="/api/console", dependencies=[Depends(signed_in)])


class Login(BaseModel):
    user: str
    password: str


@login.post("/login")
async def sign_in(body: Login, request: Request, response: Response) -> dict:
    limit_calls(f"login:{caller(request)}", 10)
    s = settings()
    good = hmac.compare_digest(body.user.encode(), s.ops_user.encode())
    good &= hmac.compare_digest(body.password.encode(), s.ops_password.encode())
    if not good or not s.ops_password:
        raise HTTPException(401, "Wrong user name or password")
    response.set_cookie(
        COOKIE, _signer().dumps(body.user), max_age=WEEK, httponly=True, samesite="strict",
        secure=request.headers.get("x-forwarded-proto") == "https",
    )  # fmt: skip
    return {"user": body.user}


@login.post("/logout")
async def sign_out(response: Response) -> dict:
    response.delete_cookie(COOKIE)
    return {}


@login.get("/me")
async def me(user: User) -> dict:
    return {"user": user}


LIST = """
select c.id, c.status, c.outcome, c.handoff_reason, c.lang, c.source, c.updated_at, c.created_at,
       c.reminded_at, n.awb, n.brand, n.reason, n.customer_name, n.address->>'city' as city,
       n.cod_amount::int as amount, last.text as last_text, last.sender as last_sender
from conversations c
join ndrs n on n.id = c.ndr
left join lateral (
    select text, sender from messages where conversation_id = c.id order by id desc limit 1
) last on true
where not c.superseded
  and (%(status)s = '' or c.status = %(status)s or (%(status)s = 'resolved' and c.status = 'closed'))
  and (%(outcome)s = '' or c.outcome = %(outcome)s)
  and (%(reason)s = '' or n.reason = %(reason)s)
  and (%(brand)s = '' or n.brand = %(brand)s)
  and (%(lang)s = '' or c.lang = %(lang)s)
  and (%(source)s = '' or c.source = %(source)s)
  and (%(q)s = '' or n.awb ilike %(like)s or n.customer_name ilike %(like)s)
order by (c.status = 'human') desc, c.updated_at desc
limit %(limit)s
"""


class Search(BaseModel):
    status: str = ""
    outcome: str = ""
    reason: str = ""
    brand: str = ""
    lang: str = ""
    source: str = ""
    q: Text = ""
    limit: int = Field(50, ge=1, le=500)


@router.post("/conversations")
async def conversations(search: Search, request: Request) -> dict:
    """A POST, because people search by name and a URL ends up in logs."""
    filters = {**search.model_dump(), "like": f"%{search.q}%"}
    counts = await db.rows(
        "select status, count(*)::int as n from conversations where not superseded group by status"
    )
    backlog = await db.row(
        """select count(*)::int as n from ndrs n join tenants t on t.id = n.tenant_id
           where t.kind = 'desk' and n.tms_status = 'NDR' and not n.desk_asked
             and not exists (select 1 from conversations where ndr = n.id)"""
    )
    feed = request.app.state.feed
    return {
        "items": await db.named(LIST, filters),
        "counts": {c["status"]: c["n"] for c in counts},
        "backlog": backlog["n"],
        "starting": len(feed.waiting),
        "chat_hours": request.app.state.service.in_chat_hours(),
    }


@router.get("/conversations/{cid}")
async def conversation(cid: str, request: Request) -> dict:
    c = await db.row(
        """select c.id, c.status, c.outcome, c.handoff_reason, c.lang, c.source, c.created_at,
                  c.replied_at, c.resolved_at, c.reminded_at, c.due_at, c.memory, n.awb, n.ndr_id,
                  n.brand, n.reason, n.remark, n.customer_name, right(n.phone, 4) as phone_end,
                  n.address, n.item, n.payment_mode, n.cod_amount::int as amount, n.attempt_no,
                  n.failed_at, n.tms_status, n.next_attempt, n.phone,
                  exists (select 1 from whatsapp where conversation_id = c.id) as on_whatsapp,
                  coalesce((select calls from brands where name = n.brand), false)
                      or c.source = 'demo' as calls_if_silent
           from conversations c join ndrs n on n.id = c.ndr where c.id = %s""",
        cid,
    )
    if not c:
        raise HTTPException(404, "Unknown conversation")
    calls = request.app.state.service.calls
    c["can_call"] = calls.can_ring(c["source"], c.pop("phone"), by_desk=True)
    memory = c.pop("memory")
    c["note"], c["asked"] = memory.get("note"), memory.get("asked")
    c["messages"] = await db.rows(
        "select id, sender, text, at from messages where conversation_id = %s order by id", cid
    )
    c["unconfirmed"] = await db.rows(
        """select action, body->>'date' as date, body->>'slot' as slot from writes
           where conversation_id = %s and status = 'pending' and not withdrawn order by id""",
        cid,
    )
    c["events"] = await db.rows(
        "select id, kind, detail, at from events where conversation_id = %s order by id", cid
    )
    return c


@router.get("/conversations/{cid}/tms")
async def tms_state(cid: str, request: Request) -> dict:
    """The shipment and its timeline, straight from the TMS. Each call counts against the
    thirty a minute of the brand's key, so nobody may use them up from here."""
    n = await db.row(
        """select n.tenant_id, n.awb, c.source from conversations c join ndrs n on n.id = c.ndr
           where c.id = %s""",
        cid,
    )
    if not n:
        raise HTTPException(404)
    limit_calls(f"desk tms {n['source']}", 6 if n["source"] == "eval" else 20)
    try:
        return await (await request.app.state.service.tms(n["tenant_id"])).shipment(n["awb"])
    except TmsError as e:
        raise HTTPException(503, f"TMS is not answering ({e.code})") from None


async def not_in_a_test(cid: str, request: Request) -> None:
    if wait := await request.app.state.service.test_running(cid):
        raise HTTPException(
            409, f"A scripted test is using this chat. You can step in after {wait} quiet seconds."
        )


STEPS_IN = [Depends(not_in_a_test)]


@router.post("/conversations/{cid}/takeover", dependencies=STEPS_IN)
async def take_over(cid: str, request: Request, user: User) -> dict:
    await request.app.state.service.take_over(cid, user)
    return {}


@router.post("/conversations/{cid}/release", dependencies=STEPS_IN)
async def release(cid: str, request: Request, user: User) -> dict:
    await request.app.state.service.release(cid, user)
    return {}


WHY_NO_CALL = {
    "OPTED_OUT": "This customer said STOP. They must not be called.",
    "NEWER_CHAT": "A newer chat has started for this parcel. Open that one.",
    "STILL_SAVING": "The TMS has not confirmed the last change yet. Try again in a minute.",
    "NOT_WAITING": "This parcel is no longer waiting for an answer.",
    "NO_PHONE": "Phone calls are not set up.",
    "TOO_LATE": "Calls go out between 9 am and 9 pm.",
    "ENOUGH_TODAY": "The limit of 20 calls a day is used up.",
    "TMS_SILENT": "The TMS does not answer, so we cannot check if the parcel still waits.",
    "ALREADY_RINGING": "A call to this customer is already on.",
}


@router.post("/conversations/{cid}/call", dependencies=STEPS_IN)
async def call(cid: str, request: Request, user: User) -> dict:
    if refused := await request.app.state.service.call(cid, user):
        raise HTTPException(409, WHY_NO_CALL[refused])
    return {}


class Reply(BaseModel):
    text: Text = Field(min_length=1, max_length=1000)


@router.post("/conversations/{cid}/reply", dependencies=STEPS_IN)
async def reply(cid: str, body: Reply, request: Request, user: User) -> dict:
    if not await request.app.state.service.desk_reply(cid, body.text, user):
        raise HTTPException(409, "This customer said STOP. They must not be messaged.")
    return {}


class DeskAction(BaseModel):
    action: Literal["reattempt", "prepaid", "rto"]
    date: Date | None = None
    slot: str = ""


@router.post("/conversations/{cid}/action", dependencies=STEPS_IN)
async def act(cid: str, body: DeskAction, request: Request, user: User) -> dict:
    service = request.app.state.service
    if body.action == "reattempt":
        if (
            not body.date
            or body.slot not in SLOTS
            or problem(body.date, body.slot, service.clock())
        ):
            raise HTTPException(422, "Pick a day within 3 days, not a Sunday, and a slot")
        payload = {
            "date": body.date.isoformat(),
            "slot": body.slot,
            "note": f"Booked by desk ({user})",
        }
    else:
        payload = {"mode": "prepaid"} if body.action == "prepaid" else {"reason": f"Desk ({user})"}
    written = await service.desk_action(cid, body.action, payload, user)
    if written.status == "rejected":
        why = {
            "ALREADY_BOOKED": "A re-attempt is already booked. A second one would double-book the courier.",
            "OPTED_OUT": "This customer said STOP, so nothing can be changed or sent from here.",
            "RETURNED": "This parcel is already on its way back to the seller.",
            "STILL_SAVING": "The TMS has not confirmed the last change yet. Try again in a minute.",
            "NEWER_CHAT": "A newer chat has started for this parcel. Open that one.",
            "NOT_WAITING": "The TMS says this parcel is no longer waiting for a re-attempt.",
            "BAD_DATE": "That slot is already over. Pick a later one.",
            "LANDED_LATE": "An older request went through after all. Check the parcel first.",
        }
        raise HTTPException(409, why.get(written.code, f"TMS said {written.code}"))
    return {"status": written.status}


class Outreach(BaseModel):
    count: int = Field(ge=1, le=25)


@router.post("/outreach")
async def outreach(body: Outreach, request: Request) -> dict:
    return {"queued": await request.app.state.feed.contact_backlog(body.count)}


@router.get("/metrics")
async def numbers(source: str = "") -> dict:
    return await metrics.summary(source)


class BrandConfig(BaseModel):
    name: str
    tone: Literal["friendly", "formal"]
    actions: list[Literal["reattempt", "address", "prepaid", "rto"]]
    languages: list[Literal["en", "hinglish", "hi", "ta"]] = Field(min_length=1)
    calls: bool = False


@router.get("/brands")
async def brands() -> list[dict]:
    return await db.rows(
        """select b.name, coalesce(c.tone, 'friendly') as tone,
                  coalesce(c.actions, '{reattempt,address,prepaid,rto}') as actions,
                  coalesce(c.languages, '{en,hinglish,hi,ta}') as languages,
                  coalesce(c.calls, false) as calls, b.ndrs
           from (select brand as name, count(*)::int as ndrs from ndrs group by brand) b
           left join brands c on c.name = b.name order by b.name"""
    )


@router.put("/brands")
async def save_brand(body: BrandConfig) -> dict:
    actions = sorted({"reattempt", *body.actions})
    languages = [lang for lang in replies.LANGUAGES if lang in body.languages]
    await db.run(
        """insert into brands (name, tone, actions, languages, calls) values (%s, %s, %s, %s, %s)
           on conflict (name) do update set tone = excluded.tone, actions = excluded.actions,
                  languages = excluded.languages, calls = excluded.calls""",
        body.name, body.tone, actions, languages, body.calls,
    )  # fmt: skip
    return {}


@router.get("/stream")
async def console_stream() -> StreamingResponse:
    return event_stream(live.CONSOLE)
