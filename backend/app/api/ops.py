"""Ops endpoints: a shipment's timeline and a manual reminder sweep for demos.

Mounted only when ADMIN_TOKEN is set, and every call needs "Authorization: Bearer <token>".
The console's own login replaces this for people; the token stays for scripts.
"""

import hmac
import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import ChatLinks
from app.db.enums import TimelineEventType
from app.db.repositories import ShipmentRepository, TimelineRepository
from app.workers.reminders import ReminderSweeper


def _require_admin(request: Request) -> None:
    expected = request.app.state.settings.admin_token
    scheme, _, given = request.headers.get("Authorization", "").partition(" ")
    if (
        expected is None
        or scheme.lower() != "bearer"
        or not hmac.compare_digest(given.encode(), expected.get_secret_value().encode())
    ):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Missing or wrong token",
            headers={"WWW-Authenticate": "Bearer"},
        )  # fmt: skip


router = APIRouter(prefix="/api", tags=["ops"], dependencies=[Depends(_require_admin)])


class Event(BaseModel):
    id: int
    type: TimelineEventType
    at: datetime
    conversation_id: uuid.UUID | None
    data: dict[str, Any]


class Timeline(BaseModel):
    awb: str
    shipment_id: int
    events: list[Event]
    # Pass as `after` for the next page; null when this page is the last.
    next_after: int | None


class Swept(BaseModel):
    reminded: int = 0
    no_response: int = 0
    busy: int = 0
    failed: int = 0
    skipped: int = 0


@router.get("/shipments/{awb}/timeline", response_model=Timeline)
async def shipment_timeline(
    awb: str,
    request: Request,
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    shipment_id: Annotated[int | None, Query(description="when tenants share an AWB")] = None,
) -> Timeline:
    """Oldest first. Event data never holds personal details."""
    sessions: async_sessionmaker[AsyncSession] = request.app.state.sessions
    async with sessions() as session:
        ids = await ShipmentRepository(session).ids_for_awb(awb)
        if shipment_id is not None:
            ids = [i for i in ids if i == shipment_id]
        if not ids:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown AWB")
        rows = await TimelineRepository(session).for_shipment(ids[0], limit + 1, after)
    events = [
        Event(id=r.id, type=r.type, at=r.created_at, conversation_id=r.conversation_id,
              data=r.data)
        for r in rows[:limit]
    ]  # fmt: skip
    return Timeline(
        awb=awb,
        shipment_id=ids[0],
        events=events,
        next_after=events[-1].id if len(rows) > limit else None,
    )


class ChatLink(BaseModel):
    path: str


@router.get("/conversations/{conversation_id}/chat-link", response_model=ChatLink)
async def chat_link(conversation_id: uuid.UUID, request: Request) -> ChatLink:
    """The customer's chat page for this conversation (the link the customer would get)."""
    links: ChatLinks = request.app.state.links
    return ChatLink(path=f"/chat/{links.token(conversation_id)}")


@router.post("/admin/reminders/sweep", response_model=Swept)
async def sweep_reminders(request: Request) -> Swept:
    """Run one reminder pass now, instead of waiting for the worker's next one."""
    sweeper: ReminderSweeper = request.app.state.reminders
    return Swept(**await sweeper.sweep())
