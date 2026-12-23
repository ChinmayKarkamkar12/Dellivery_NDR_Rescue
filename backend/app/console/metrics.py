"""Is the pilot working? Every number, with its definition.

All counts are over conversations whose NDR reached us in the chosen days (IST).
- contacted: we sent at least one message
- replied: the customer sent at least one message
- confirmed: the customer confirmed an outcome
- resolved: a re-attempt, address, prepaid or return write was accepted by the TMS
- rescued: resolved, and not as a return to origin
- rescued %: rescued / contacted
- time to resolve: from the NDR reaching us to the TMS accepting the write
- cost per rescue: what all these conversations cost (model calls at list price, plus an assumed
  price per message we sent), divided by the rescued ones
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, fields
from datetime import datetime

from sqlalchemy import Exists, Float, and_, exists, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.queries import Filters, _joined, apply_filters
from app.db.enums import Action, ConversationState, Direction, OutboxStatus
from app.db.models import Brand, Conversation, LlmCall, Message, NdrEvent, OutboxEntry, Outcome
from app.tms.dates import IST

# What a rescued parcel saves the brand: the two-way freight of a return, from the client.
SAVED_PER_RESCUE_INR = (150, 200)
_RESCUES = (Action.REATTEMPT, Action.ADDRESS_UPDATE, Action.PREPAID)
_RESOLVES = (*_RESCUES, Action.RTO)


@dataclass(frozen=True)
class Record:
    """One conversation, reduced to what the numbers need."""

    reason_code: str
    language: str | None
    brand: str
    state: ConversationState
    created_at: datetime
    contacted: bool
    replied: bool
    confirmed: bool
    resolved_by: Action | None
    resolved_at: datetime | None
    messages_out: int = 0
    llm_cost_usd: float = 0.0

    @property
    def rescued(self) -> bool:
        return self.resolved_by in _RESCUES


@dataclass(frozen=True)
class Group:
    name: str
    contacted: int
    rescued: int
    rescued_pct: float | None


@dataclass(frozen=True)
class Numbers:
    ndrs: int
    contacted: int
    replied: int
    confirmed: int
    resolved: int
    rescued: int
    rescued_pct: float | None
    median_resolve_s: float | None
    p90_resolve_s: float | None
    saved_low_inr: int
    saved_high_inr: int
    outcomes: dict[str, int]  # contacted conversations, by how they stand
    by_reason: list[Group]
    by_language: list[Group]
    by_brand: list[Group]
    by_day: list[Group]  # name is the IST date


def percent(part: int, whole: int) -> float | None:
    return round(100 * part / whole, 1) if whole else None


def percentile(values: Sequence[float], q: float) -> float | None:
    """Linear interpolation between the two nearest values."""
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


@dataclass(frozen=True)
class Cost:
    llm_inr: float
    messages: int
    messaging_inr: float
    total_inr: float
    per_rescue_inr: float | None


def cost_of(records: Sequence[Record], usd_inr: float, message_inr: float) -> Cost:
    llm = sum(r.llm_cost_usd for r in records) * usd_inr
    messages = sum(r.messages_out for r in records)
    total = llm + messages * message_inr
    rescued = sum(r.contacted and r.rescued for r in records)
    return Cost(
        llm_inr=round(llm, 2),
        messages=messages,
        messaging_inr=round(messages * message_inr, 2),
        total_inr=round(total, 2),
        per_rescue_inr=round(total / rescued, 2) if rescued else None,
    )


def outcome_of(record: Record) -> str:
    if record.resolved_by is not None:
        return record.resolved_by.value
    match record.state:
        case ConversationState.OPTED_OUT:
            return "opted_out"
        case ConversationState.CLOSED_ABUSE:
            return "abuse"
        case ConversationState.ESCALATED:
            return "handed_to_person"
        case ConversationState.NO_RESPONSE:
            return "no_response"
    return "in_progress"


def _groups(records: Iterable[tuple[str, Record]]) -> list[Group]:
    totals: dict[str, list[int]] = {}
    for name, record in records:
        total = totals.setdefault(name, [0, 0])
        total[0] += record.contacted
        total[1] += record.contacted and record.rescued
    return [
        Group(name, contacted, rescued, percent(rescued, contacted))
        for name, (contacted, rescued) in totals.items()
    ]


def _biggest_first(groups: list[Group]) -> list[Group]:
    return sorted(groups, key=lambda g: (-g.contacted, g.name))


def calculate(records: Sequence[Record]) -> Numbers:
    contacted = [r for r in records if r.contacted]
    resolved = [r for r in contacted if r.resolved_by is not None]
    rescued = sum(r.rescued for r in resolved)
    times = [
        (r.resolved_at - r.created_at).total_seconds()
        for r in resolved
        if r.resolved_at is not None
    ]
    outcomes: dict[str, int] = {}
    for record in contacted:
        outcomes[outcome_of(record)] = outcomes.get(outcome_of(record), 0) + 1
    low, high = SAVED_PER_RESCUE_INR
    return Numbers(
        ndrs=len(records),
        contacted=len(contacted),
        replied=sum(r.replied for r in contacted),
        confirmed=sum(r.confirmed for r in contacted),
        resolved=len(resolved),
        rescued=rescued,
        rescued_pct=percent(rescued, len(contacted)),
        median_resolve_s=percentile(times, 0.5),
        p90_resolve_s=percentile(times, 0.9),
        saved_low_inr=rescued * low,
        saved_high_inr=rescued * high,
        outcomes=outcomes,
        by_reason=_biggest_first(_groups((r.reason_code, r) for r in contacted)),
        by_language=_biggest_first(_groups((r.language or "unknown", r) for r in contacted)),
        by_brand=_biggest_first(_groups((r.brand, r) for r in contacted)),
        by_day=sorted(
            _groups((r.created_at.astimezone(IST).date().isoformat(), r) for r in contacted),
            key=lambda g: g.name,
        ),
    )


async def records(session: AsyncSession, filters: Filters) -> list[Record]:
    def sent(direction: Direction) -> Exists:
        return exists().where(
            and_(Message.conversation_id == Conversation.id, Message.direction == direction)
        )

    resolving = (
        select(OutboxEntry.conversation_id, OutboxEntry.action, OutboxEntry.completed_at)
        .where(OutboxEntry.status == OutboxStatus.DONE, OutboxEntry.action.in_(_RESOLVES))
        # One row per conversation: its first accepted write.
        .ext(distinct_on(OutboxEntry.conversation_id))
        .order_by(OutboxEntry.conversation_id, OutboxEntry.completed_at, OutboxEntry.id)
        .subquery()
    )
    query = apply_filters(
        _joined(
            select(
                NdrEvent.reason_code,
                Conversation.language,
                Brand.name.label("brand"),
                Conversation.state,
                Conversation.created_at,
                sent(Direction.OUT).label("contacted"),
                sent(Direction.IN).label("replied"),
                exists().where(Outcome.conversation_id == Conversation.id).label("confirmed"),
                resolving.c.action.label("resolved_by"),
                resolving.c.completed_at.label("resolved_at"),
                select(func.count())
                .where(
                    Message.conversation_id == Conversation.id,
                    Message.direction == Direction.OUT,
                )
                .scalar_subquery()
                .label("messages_out"),
                select(func.coalesce(func.sum(LlmCall.cost_usd), 0).cast(Float))
                .where(LlmCall.conversation_id == Conversation.id)
                .scalar_subquery()
                .label("llm_cost_usd"),
            ).select_from(Conversation)
        ),
        filters,
    ).outerjoin(resolving, resolving.c.conversation_id == Conversation.id)
    rows = (await session.execute(query)).mappings()
    return [Record(**{field.name: row[field.name] for field in fields(Record)}) for row in rows]


@dataclass(frozen=True)
class LlmProvider:
    provider: str
    attempts: int
    failures: dict[str, int]  # by how the attempt failed


@dataclass(frozen=True)
class LlmUse:
    requests: int
    failovers: int  # requests whose first attempt failed
    unanswered: int  # no provider answered, so the rules did
    cost_usd: float  # at list price
    providers: list[LlmProvider]


async def llm_use(session: AsyncSession, since: datetime | None) -> LlmUse:
    where = [LlmCall.created_at >= since] if since else []
    per_request = (
        select(
            LlmCall.request_id,
            func.bool_or(LlmCall.status == "ok").label("ok"),
            func.bool_or(and_(LlmCall.attempt == 1, LlmCall.status != "ok")).label("failed_first"),
        )
        .where(*where)
        .group_by(LlmCall.request_id)
        .subquery()
    )
    requests, failovers, unanswered = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(per_request.c.failed_first),
                func.count().filter(~per_request.c.ok),
            ).select_from(per_request)
        )
    ).one()
    cost = await session.scalar(select(func.sum(LlmCall.cost_usd)).where(*where))
    rows = await session.execute(
        select(LlmCall.provider, LlmCall.status, func.count())
        .where(*where)
        .group_by(LlmCall.provider, LlmCall.status)
    )
    providers: dict[str, tuple[int, dict[str, int]]] = {}
    for provider, status, count in rows.all():
        attempts, failures = providers.get(provider, (0, {}))
        if status != "ok":
            failures[status] = count
        providers[provider] = (attempts + count, failures)
    return LlmUse(
        requests=requests,
        failovers=failovers,
        unanswered=unanswered,
        cost_usd=float(cost or 0),
        providers=[LlmProvider(name, *values) for name, values in sorted(providers.items())],
    )
