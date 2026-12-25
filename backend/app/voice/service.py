"""Calls a customer who never answered the chat, and turns their key presses into the same
messages a tap on a chat chip sends. So a call books nothing the chat couldn't: the same
read-back, the same yes, the same outbox.

Every call rings the one configured number (`VOICE_CALL_TO`), never the number on the
shipment: sandbox customers are made up, and their numbers may belong to strangers.

The script's address carries a signed pass for that one conversation, good for a few minutes.
It is our own check, not Twilio's request signature, which didn't match on a trial account.
"""

import asyncio
import hashlib
import hmac
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from enum import StrEnum

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.chat import ChatService, ChatView
from app.agent.orchestrator import ConversationNotFound, Orchestrator
from app.core.logging import get_logger
from app.db.enums import ConversationState, Sender, TimelineEventType
from app.db.models import Conversation, Shipment, TimelineEvent
from app.db.repositories import TimelineRepository
from app.tms.dates import IST
from app.voice import speech

logger = get_logger(__name__)

API = "https://api.twilio.com/2010-04-01/Accounts"
CALL_HOURS = range(9, 21)  # IST; automatic calls only
# A trial account waits 5 seconds for an answer (15 otherwise), and a write can take longer.
REPLY_WAIT_S = 3.5
# Longer than any call: ringing, then at most 10 minutes of talking.
PASS_S = 15 * 60
# Only while the bot is waiting for this customer.
_CALLABLE = frozenset(
    {
        ConversationState.OPENED,
        ConversationState.COLLECTING,
        ConversationState.CONFIRMING,
        ConversationState.NO_RESPONSE,
    }
)


class CallResult(StrEnum):
    CALLED = "called"
    ALREADY_CALLED = "already_called"
    DAILY_LIMIT = "daily_limit"
    NOT_ALLOWED = "not_allowed"  # opted out, taken over, or nothing left to ask
    OUTSIDE_HOURS = "outside_hours"
    FAILED = "failed"


class VoiceCalls:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        chat: ChatService,
        orchestrator: Orchestrator,
        http: httpx.AsyncClient,
        *,
        account_sid: str,
        auth_token: str,
        from_number: str,
        to_number: str,
        base_url: str,
        secret: str,
        per_day: int,
        reply_wait_s: float = REPLY_WAIT_S,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._sessions = sessions
        self._chat = chat
        self._orchestrator = orchestrator
        self._http = http
        self._sid = account_sid
        self._token = auth_token
        self._from = from_number
        self._to = to_number
        self.base_url = base_url.rstrip("/")
        self._secret = secret.encode()
        self._per_day = per_day
        self._reply_wait_s = reply_wait_s
        self._now = now
        self._unfinished: set[asyncio.Task[list[str]]] = set()

    # Placing a call

    async def call(self, conversation_id: uuid.UUID, by: str | None = None) -> CallResult:
        """`by` is the console user who asked; None for the automatic call after silence.
        One call per conversation, and a daily limit: minutes are few, and the console's
        demo password is public."""
        async with self._sessions.begin() as session:
            # One claim at a time, so two can't both take the last call of the day.
            await session.execute(select(func.pg_advisory_xact_lock(func.hashtext("voice_call"))))
            row = (
                await session.execute(
                    select(Conversation, Shipment)
                    .join(Shipment, Shipment.id == Conversation.shipment_id)
                    .where(Conversation.id == conversation_id)
                    .with_for_update(of=Conversation)
                )
            ).first()
            if row is None:
                raise ConversationNotFound(str(conversation_id))
            conversation, shipment = row
            refused = await self._refusal(session, conversation, shipment, automatic=by is None)
            if refused is not None:
                return refused
            await TimelineRepository(session).append(
                shipment.id,
                TimelineEventType.VOICE_CALL,
                {"by": by or "no_response"},
                conversation_id,
            )
            shipment_id = shipment.id
        # Recorded first, then dialled: a crash in between costs a call, never a second one.
        error = await self._dial(conversation_id)
        if error is None:
            logger.info("voice_call_placed", conversation_id=str(conversation_id))
            return CallResult.CALLED
        logger.warning("voice_call_failed", conversation_id=str(conversation_id), error=error)
        async with self._sessions.begin() as session:
            await TimelineRepository(session).append(
                shipment_id,
                TimelineEventType.VOICE_CALL_FAILED,
                {"error": error},
                conversation_id,
            )
        return CallResult.FAILED

    async def _refusal(
        self,
        session: AsyncSession,
        conversation: Conversation,
        shipment: Shipment,
        *,
        automatic: bool,
    ) -> CallResult | None:
        if (
            shipment.opted_out_at is not None
            or conversation.bot_paused
            or conversation.state not in _CALLABLE
        ):
            return CallResult.NOT_ALLOWED
        if automatic and self._now().astimezone(IST).hour not in CALL_HOURS:
            return CallResult.OUTSIDE_HOURS

        async def count(event: TimelineEventType, *where: object) -> int:
            query = (
                select(func.count()).select_from(TimelineEvent).where(TimelineEvent.type == event)
            )
            return await session.scalar(query.where(*where)) or 0  # type: ignore[arg-type]

        here = TimelineEvent.conversation_id == conversation.id
        placed = await count(TimelineEventType.VOICE_CALL, here)
        if placed > await count(TimelineEventType.VOICE_CALL_FAILED, here):
            return CallResult.ALREADY_CALLED  # a failed one may be tried again
        today = TimelineEvent.created_at > func.now() - timedelta(days=1)
        # A refused call used no minutes, so it doesn't count.
        used = await count(TimelineEventType.VOICE_CALL, today)
        if used - await count(TimelineEventType.VOICE_CALL_FAILED, today) >= self._per_day:
            return CallResult.DAILY_LIMIT
        return None

    async def _dial(self, conversation_id: uuid.UUID) -> str | None:
        """Ask Twilio to ring. Returns a short error without personal data, or None."""
        try:
            response = await self._http.post(
                f"{API}/{self._sid}/Calls.json",
                auth=(self._sid, self._token),
                # Nothing more: a trial account refuses a call with other settings.
                data={
                    "To": self._to,
                    "From": self._from,
                    "Url": self._url(conversation_id),
                },
                timeout=10.0,
            )
        except httpx.HTTPError as error:
            return type(error).__name__
        if response.is_success:
            return None
        return _why(response)

    # Answering it

    def _url(self, conversation_id: uuid.UUID) -> str:
        expires = int(self._now().timestamp()) + PASS_S
        ticket = f"{expires}.{self._sign(conversation_id, expires)}"
        return f"{self.base_url}/api/voice/{conversation_id}/{ticket}"

    def _sign(self, conversation_id: uuid.UUID, expires: int) -> str:
        message = f"voice-call:v1:{conversation_id}:{expires}".encode()
        return hmac.new(self._secret, message, hashlib.sha256).hexdigest()[:32]

    def admits(self, conversation_id: uuid.UUID, ticket: str) -> bool:
        expires, _, signature = ticket.partition(".")
        if not (expires.isascii() and expires.isdigit() and len(expires) < 12):
            return False
        expected = self._sign(conversation_id, int(expires))
        return hmac.compare_digest(signature.encode(), expected.encode()) and int(expires) > (
            self._now().timestamp()
        )

    async def menu(self, conversation_id: uuid.UUID) -> str:
        """What has been said since the customer last spoke, and the keys that answer it."""
        view = await self._chat.view(conversation_id)
        return self._speak(view, _unanswered(view))

    async def press(self, conversation_id: uuid.UUID, digit: str, after: int) -> str:
        """`after` is the last message the caller heard. If the chat moved on since, read
        the new one instead: a key must never answer a question they haven't heard."""
        view = await self._chat.view(conversation_id)
        chips = view.quick_replies
        choice = int(digit) - 1 if digit.isdigit() else -1
        if _last_id(view) != after or not 0 <= choice < len(chips):
            return self._speak(view, _unanswered(view))
        turn = asyncio.create_task(self._orchestrator.handle(conversation_id, chips[choice].text))
        self._unfinished.add(turn)
        turn.add_done_callback(self._finished)
        done, _ = await asyncio.wait({turn}, timeout=self._reply_wait_s)
        if not done:
            return speech.tell([], speech.WORKING[view.language], view.language)
        replies = turn.result()
        return self._speak(await self._chat.view(conversation_id), replies)

    def _finished(self, turn: "asyncio.Task[list[str]]") -> None:
        self._unfinished.discard(turn)
        if not turn.cancelled() and turn.exception() is not None:
            logger.error("voice_turn_failed", error=type(turn.exception()).__name__)

    def _speak(self, view: ChatView, texts: list[str]) -> str:
        labels = [chip.label for chip in view.quick_replies][:9]
        if not labels:
            return speech.tell(texts, speech.BYE[view.language], view.language)
        action = f"{self._url(view.conversation_id)}/key?after={_last_id(view)}"
        return speech.ask(texts, labels, view.language, action)


def _why(response: httpx.Response) -> str:
    """Twilio's reason, with every number blanked: its message can quote a phone number,
    and the timeline and logs must hold none."""
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return f"http_{response.status_code}"
    code = body.get("code")
    message = body.get("message") or body.get("detail") or body.get("title") or ""
    message = re.sub(r"\+?\d[\d\s().-]{3,}\d", "[number]", str(message))[:200]
    reason = f"http_{response.status_code}" + (f"_code_{code}" if code else "")
    return f"{reason}: {message}" if message else reason


def _last_id(view: ChatView) -> int:
    return view.messages[-1].id if view.messages else 0


def _unanswered(view: ChatView) -> list[str]:
    texts: list[str] = []
    for message in reversed(view.messages):
        if message.sender is Sender.CUSTOMER:
            break
        texts.append(message.text)
    if not texts:  # they spoke last: say the last thing we did
        texts = [m.text for m in view.messages if m.sender is not Sender.CUSTOMER][-1:]
    return texts[::-1]
