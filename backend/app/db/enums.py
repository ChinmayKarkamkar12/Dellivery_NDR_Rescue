from enum import StrEnum


class Language(StrEnum):
    EN = "en"
    HI = "hi"
    HINGLISH = "hinglish"
    TA = "ta"


class ReasonCode(StrEnum):
    CUSTOMER_NOT_REACHABLE = "CUSTOMER_NOT_REACHABLE"
    ADDRESS_ISSUE = "ADDRESS_ISSUE"
    FUTURE_DELIVERY_REQUESTED = "FUTURE_DELIVERY_REQUESTED"
    CUSTOMER_REFUSED = "CUSTOMER_REFUSED"
    COD_NOT_READY = "COD_NOT_READY"


class Tone(StrEnum):
    FORMAL = "formal"
    FRIENDLY = "friendly"


class Action(StrEnum):
    """Something we can write to the TMS."""

    REATTEMPT = "reattempt"
    ADDRESS_UPDATE = "address_update"
    PREPAID = "prepaid"
    RTO = "rto"
    OPT_OUT = "opt_out"


class ConversationState(StrEnum):
    NEW = "NEW"
    OPENED = "OPENED"
    COLLECTING = "COLLECTING"
    CONFIRMING = "CONFIRMING"
    WRITING_BACK = "WRITING_BACK"
    RESOLVED = "RESOLVED"
    RTO_CONFIRMED = "RTO_CONFIRMED"
    OPTED_OUT = "OPTED_OUT"
    CLOSED_ABUSE = "CLOSED_ABUSE"
    ESCALATED = "ESCALATED"
    NO_RESPONSE = "NO_RESPONSE"


class Direction(StrEnum):
    IN = "in"
    OUT = "out"


class Sender(StrEnum):
    CUSTOMER = "customer"
    BOT = "bot"
    HUMAN = "human"


class OutboxStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    DEAD = "dead"  # gave up; the write may or may not have happened
    CANCELLED = "cancelled"  # never sent


class TimelineEventType(StrEnum):
    """Stored without a database check, so adding a type needs no migration."""

    NDR_RECEIVED = "ndr_received"
    CONVERSATION_CREATED = "conversation_created"
    MESSAGE_IN = "message_in"
    MESSAGE_OUT = "message_out"
    LLM_DECISION = "llm_decision"
    GUARD_BLOCKED = "guard_blocked"
    OUTCOME_PROPOSED = "outcome_proposed"
    OUTCOME_CONFIRMED = "outcome_confirmed"
    TMS_CALL = "tms_call"
    TMS_RETRY = "tms_retry"
    TMS_RECONCILED = "tms_reconciled"
    REMINDER_SENT = "reminder_sent"
    VOICE_CALL = "voice_call"
    VOICE_CALL_FAILED = "voice_call_failed"
    TAKEOVER_STARTED = "takeover_started"
    TAKEOVER_ENDED = "takeover_ended"
    PII_REVEALED = "pii_revealed"
    OPTED_OUT = "opted_out"
    CLOSED = "closed"
