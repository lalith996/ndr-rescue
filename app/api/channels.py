"""Where Meta and Twilio reach us. Both sign what they send."""

import hmac
import json
import logging

from fastapi import APIRouter, HTTPException, Request, Response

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
