"""Twilio's webhooks for a call in progress. Mounted only when calling is configured, and
every request must carry Twilio's signature."""

import uuid
from typing import Annotated
from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.agent.orchestrator import ConversationNotFound
from app.voice.service import VoiceCalls

router = APIRouter(prefix="/api/voice", tags=["voice"])


async def _form(request: Request) -> dict[str, str]:
    calls: VoiceCalls | None = request.app.state.voice
    if calls is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    fields = parse_qsl((await request.body()).decode(errors="replace"), keep_blank_values=True)
    path = request.url.path
    if request.url.query:
        path = f"{path}?{request.url.query}"
    if not calls.signed(path, fields, request.headers.get("X-Twilio-Signature", "")):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bad signature")
    return dict(fields)


Signed = Annotated[dict[str, str], Depends(_form)]


def _twiml(body: str) -> Response:
    return Response(body, media_type="application/xml")


@router.post("/{conversation_id}")
async def answered(conversation_id: uuid.UUID, request: Request, form: Signed) -> Response:
    calls: VoiceCalls = request.app.state.voice
    try:
        return _twiml(await calls.menu(conversation_id))
    except ConversationNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown conversation") from None


@router.post("/{conversation_id}/key")
async def key(conversation_id: uuid.UUID, after: int, request: Request, form: Signed) -> Response:
    calls: VoiceCalls = request.app.state.voice
    try:
        return _twiml(await calls.press(conversation_id, form.get("Digits", ""), after))
    except ConversationNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown conversation") from None
