"""Where Meta and Twilio reach us. Both sign what they send."""

import hmac
import json
import logging
from urllib.parse import parse_qsl
from xml.sax.saxutils import escape

from fastapi import APIRouter, HTTPException, Request, Response

from app import db
from app.calls import Line, is_signed
from app.config import settings

log = logging.getLogger(__name__)
router = APIRouter(prefix="/webhooks")


@router.get("/whatsapp")
async def confirm_whatsapp(request: Request) -> Response:
    """Meta calls this once, when the address is typed into its page."""
    asked, token = request.query_params, settings().whatsapp_verify_token
    given = asked.get("hub.verify_token", "")
    if not token or not hmac.compare_digest(given.encode(), token.encode()):
        raise HTTPException(403, "Wrong verify token")
    return Response(asked.get("hub.challenge", ""), media_type="text/plain")


@router.post("/whatsapp")
async def whatsapp(request: Request) -> dict:
    whatsapp = request.app.state.service.whatsapp
    if not whatsapp.on:
        raise HTTPException(404)
    body = await request.body()
    if not whatsapp.is_signed(body, request.headers.get("x-hub-signature-256", "")):
        log.warning("a WhatsApp event with a wrong signature. Check WHATSAPP_APP_SECRET")
        raise HTTPException(403, "Wrong signature")
    await whatsapp.receive(json.loads(body))
    return {}


# What Twilio reads out, and with which voice
VOICES = {
    "en": ("en-IN", "Polly.Kajal-Neural"),
    "hi": ("hi-IN", "Polly.Kajal-Neural"),
    "ta": ("ta-IN", "Google.ta-IN-Wavenet-C"),
}


async def _from_twilio(call_id: str, request: Request) -> dict:
    form = parse_qsl((await request.body()).decode(), keep_blank_values=True)
    signature = request.headers.get("x-twilio-signature", "")
    if not settings().twilio_auth_token or not is_signed(request.url.path, form, signature):
        log.warning("a call event with a wrong signature. Check TWILIO_AUTH_TOKEN and PUBLIC_URL")
        raise HTTPException(403, "Wrong signature")
    if not await db.row("select 1 from calls where id = %s and way = 'phone'", call_id):
        raise HTTPException(404)
    return dict(form)


@router.post("/voice/{call_id}/status")
async def call_ended(call_id: str, request: Request) -> dict:
    form = await _from_twilio(call_id, request)
    await request.app.state.service.calls.end(call_id, form["CallStatus"])
    return {}


@router.post("/voice/{call_id}/{step}")
async def call_goes_on(call_id: str, step: int, request: Request) -> Response:
    form = await _from_twilio(call_id, request)
    line = await request.app.state.service.calls.turn(call_id, step, form.get("Digits", ""))
    return Response(_twiml(call_id, line), media_type="application/xml")


def _twiml(call_id: str, line: Line) -> str:
    language, voice = VOICES[line.voice]
    say = (
        f'<Say language="{language}" voice="{voice}">{escape(line.aloud)}</Say>'
        if line.aloud
        else ""
    )
    here = f"/webhooks/voice/{call_id}/{line.step}"
    if line.over:
        what = f"{say}<Hangup/>"
    elif line.wait:
        what = f'{say}<Pause length="1"/><Redirect method="POST">{here}</Redirect>'
    else:
        what = (
            f'<Gather input="dtmf" numDigits="1" timeout="7" actionOnEmptyResult="true"'
            f' action="{here}">{say}</Gather>'
        )
    return f'<?xml version="1.0" encoding="UTF-8"?><Response>{what}</Response>'
