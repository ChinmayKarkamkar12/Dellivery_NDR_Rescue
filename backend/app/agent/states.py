"""Conversation state machine. Every state change goes through `transition`."""

from app.db.enums import ConversationState as S


class IllegalTransition(ValueError):
    def __init__(self, current: S, new: S) -> None:
        super().__init__(f"{current} -> {new} is not allowed")
        self.current = current
        self.new = new


# Opt-out is allowed from every state: a customer can say STOP at any time, even after the
# outcome, and it must always be honoured.
_ACTIVE_EXITS = {S.ESCALATED, S.NO_RESPONSE, S.OPTED_OUT, S.CLOSED_ABUSE}
TRANSITIONS: dict[S, frozenset[S]] = {
    S.NEW: frozenset({S.OPENED, S.ESCALATED, S.OPTED_OUT}),
    S.OPENED: frozenset({S.COLLECTING, S.CONFIRMING, *_ACTIVE_EXITS}),
    S.COLLECTING: frozenset({S.CONFIRMING, *_ACTIVE_EXITS}),
    S.CONFIRMING: frozenset({S.WRITING_BACK, S.COLLECTING, *_ACTIVE_EXITS}),
    S.WRITING_BACK: frozenset(
        {S.RESOLVED, S.RTO_CONFIRMED, S.ESCALATED, S.OPTED_OUT, S.CLOSED_ABUSE}
    ),
    # A silent customer who writes back later can carry on.
    S.NO_RESPONSE: frozenset({S.COLLECTING, S.CONFIRMING, *_ACTIVE_EXITS} - {S.NO_RESPONSE}),
    S.RESOLVED: frozenset({S.OPTED_OUT}),
    S.RTO_CONFIRMED: frozenset({S.OPTED_OUT}),
    S.ESCALATED: frozenset({S.OPTED_OUT}),
    S.CLOSED_ABUSE: frozenset({S.OPTED_OUT}),
    S.OPTED_OUT: frozenset(),
}


def can_transition(current: S, new: S) -> bool:
    return new in TRANSITIONS[current]


def transition(current: S, new: S) -> S:
    if not can_transition(current, new):
        raise IllegalTransition(current, new)
    return new
