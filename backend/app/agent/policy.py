"""The policy engine: given what the customer said, pick the next step. No I/O and no LLM.

Each NDR reason has a playbook, which is just where the conversation starts:
- not reachable: do they still want it? Then a day and a slot.
- address issue: address line, landmark and pincode.
- future delivery: a day and a slot.
- refused: why? Offer another delivery, online payment or return.
- cash not ready: online payment, or another day.

From there the customer can ask for any outcome. Nothing is written until they say yes to a
read-back of exactly what will be written. A "no" to a read-back goes back to collecting at most
twice; the third goes to a human. An address needs a house number, a landmark and a pincode
(the desk's rule); a pincode from another city is pointed out in the read-back.
"""

import json
import re
from dataclasses import asdict, dataclass, field, replace
from datetime import date, timedelta
from enum import StrEnum

from app.agent.brand import ALL_ACTIONS
from app.agent.extraction import Extraction
from app.agent.intents import Intent
from app.agent.pincodes import fits_city
from app.agent.rules import affirms
from app.agent.templates import Template
from app.db.enums import Action, ConversationState, ReasonCode
from app.tms.commands import Slot
from app.tms.dates import MAX_DAYS_AHEAD

S = ConversationState
MAX_UNCLEAR = 3  # unclear messages in a row before a human takes over
MAX_REFUSALS = 2  # "no" to a read-back this many times goes back to collecting; then a human
_DIGIT = re.compile(r"\d")
_WORKING = {S.OPENED, S.COLLECTING, S.CONFIRMING, S.NO_RESPONSE}
_ACTIONS = {Intent.REATTEMPT, Intent.ADDRESS_UPDATE, Intent.PREPAID, Intent.RTO}


class Asked(StrEnum):
    """The question the last reply asked, so a bare answer can be read against it."""

    NOTHING = "nothing"
    WANTS_IT = "wants_it"
    DAY_AND_SLOT = "day_and_slot"
    DAY = "day"
    SLOT = "slot"
    ADDRESS = "address"
    HOUSE_NUMBER = "house_number"
    PINCODE = "pincode"
    LANDMARK = "landmark"
    CONFIRM = "confirm"


@dataclass(frozen=True)
class Draft:
    """What the customer has told us so far. Stored encrypted: it can hold an address."""

    action: Action | None = None
    day: date | None = None
    slot: Slot | None = None
    line1: str | None = None
    landmark: str | None = None
    pincode: str | None = None
    landmark_asked: bool = False
    landmark_declined: bool = False  # said "no landmark" once; a second time goes to a human
    asked: Asked = Asked.NOTHING
    unclear: int = 0
    refusals: int = 0  # "no" to a read-back

    def to_json(self) -> str:
        data = asdict(self)
        data["day"] = self.day.isoformat() if self.day else None
        return json.dumps(data, ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str | None) -> "Draft":
        if not text:
            return cls()
        data = json.loads(text)
        return cls(
            action=Action(data["action"]) if data.get("action") else None,
            day=date.fromisoformat(data["day"]) if data.get("day") else None,
            slot=Slot(data["slot"]) if data.get("slot") else None,
            line1=data.get("line1"),
            landmark=data.get("landmark"),
            pincode=data.get("pincode"),
            landmark_asked=bool(data.get("landmark_asked")),
            landmark_declined=bool(data.get("landmark_declined")),
            asked=Asked(data.get("asked", Asked.NOTHING)),
            unclear=int(data.get("unclear", 0)),
            refusals=int(data.get("refusals", 0)),
        )


@dataclass(frozen=True)
class Reply:
    template: Template
    # Filled by the orchestrator: "days" lists the bookable days, the rest come from the draft.
    needs: tuple[str, ...] = ()


@dataclass(frozen=True)
class Decision:
    state: ConversationState
    draft: Draft
    replies: tuple[Reply, ...] = ()
    write: Action | None = None  # confirmed: queue this write now
    needs_human: bool = False
    rejected_pincode: str | None = None  # for the BAD_PINCODE and NOT_SERVICEABLE replies
    notes: tuple[str, ...] = field(default=())  # for the timeline: what was decided and why


@dataclass(frozen=True)
class Turn:
    state: ConversationState
    reason: ReasonCode
    draft: Draft
    reading: Extraction
    text: str
    today: date
    # The TMS's answer for the pincode in this message: None if there is none or it couldn't say.
    pincode_serviceable: bool | None = None
    city: str | None = None  # the shipment's city, to point out a pincode from elsewhere
    allowed: frozenset[Action] = ALL_ACTIONS  # what the brand offers
    max_days: int = MAX_DAYS_AHEAD  # how far ahead the brand books


def bookable_days(today: date, max_days: int = MAX_DAYS_AHEAD) -> list[date]:
    days = (today + timedelta(days=offset) for offset in range(max_days + 1))
    return [day for day in days if day.weekday() != 6]


def decide(turn: Turn) -> Decision:
    state = turn.state
    if state in (S.RESOLVED, S.RTO_CONFIRMED):
        # The TMS can't change or cancel a write, so a change of mind goes to a human.
        changed_mind = turn.reading.intent in _ACTIONS
        return Decision(
            state, turn.draft, (Reply(Template.ALREADY_DONE),), needs_human=changed_mind
        )
    if state is S.WRITING_BACK:
        return Decision(state, turn.draft, (Reply(Template.WRITE_PENDING),))
    if state not in _WORKING and state is not S.NEW:
        return Decision(state, turn.draft)  # opted out, closed or with a human: the bot is quiet
    return _Playbook(turn).run()


class _Playbook:
    def __init__(self, turn: Turn) -> None:
        self.turn = turn
        self.draft = replace(turn.draft, unclear=0)
        self.reading = turn.reading

    def run(self) -> Decision:
        intent = self.reading.intent
        asked = self.turn.draft.asked
        if asked is Asked.CONFIRM and self.turn.state is S.CONFIRMING:
            # "haan kar do": a yes with words that say nothing else.
            plain = intent is Intent.UNCLEAR and affirms(self.turn.text)
            yes = intent is Intent.CONFIRM_YES or plain or self._repeats_the_request()
            if yes and self._complete():
                return self._write()
            if intent is Intent.CONFIRM_NO:
                refusals = self.turn.draft.refusals + 1
                self.draft = replace(self.draft, refusals=refusals)
                if refusals > MAX_REFUSALS:
                    return self._handoff(self.draft, "read_back_refused")
                if not (self._gives_day_or_slot() or self._gives_address_details()):
                    draft = replace(self.draft, asked=Asked.NOTHING)
                    return self._say(S.COLLECTING, draft, Template.WHAT_TO_CHANGE)
                # "No, make it evening": the correction is read below.

        if asked is Asked.LANDMARK and intent is Intent.CONFIRM_NO:
            if self.draft.landmark_declined:
                return self._handoff(self.draft, "no_landmark")
            draft = replace(self.draft, landmark_declined=True)
            return self._ask(draft, Asked.LANDMARK, Template.LANDMARK_NEEDED)

        # A reply that isn't a read-back clears any pending one, so a later "yes" can't write.
        steered = replace(self.draft, asked=Asked.NOTHING)
        if intent is Intent.DISCOUNT:
            return self._say(S.COLLECTING, steered, Template.NO_DISCOUNT)
        if intent is Intent.OFF_TOPIC:
            return self._say(S.COLLECTING, steered, Template.OFF_TOPIC)
        if intent is Intent.RTO:
            return self._confirm(replace(self.draft, action=Action.RTO))
        if intent is Intent.PREPAID:
            return self._confirm(replace(self.draft, action=Action.PREPAID))

        if self._gives_address():
            return self._address(replace(self.draft, action=Action.ADDRESS_UPDATE))
        if self._gives_day_or_slot() or intent is Intent.REATTEMPT:
            if self.turn.reason is ReasonCode.ADDRESS_ISSUE and not self._address_known():
                # The courier couldn't find them: a new day alone won't help.
                return self._address(replace(self.draft, action=Action.ADDRESS_UPDATE))
            return self._reattempt(replace(self.draft, action=Action.REATTEMPT))
        if intent is Intent.CONFIRM_YES:
            return self._yes()
        if intent is Intent.CONFIRM_NO:
            return self._no()
        return self._unclear()

    # Outcomes

    def _reattempt(self, draft: Draft) -> Decision:
        bad_day = False
        if self.reading.day_offset is not None:
            day = self.turn.today + timedelta(days=self.reading.day_offset)
            if day in bookable_days(self.turn.today, self.turn.max_days):
                draft = replace(draft, day=day)
            else:
                bad_day = True
        if self.reading.slot is not None:
            draft = replace(draft, slot=self.reading.slot)
        if bad_day:
            return self._say(
                S.COLLECTING, replace(draft, asked=Asked.DAY), Template.BAD_DAY, ("days",)
            )
        if self.reading.out_of_hours and self.reading.slot is None:
            return self._ask(replace(draft, slot=None), Asked.SLOT, Template.BAD_TIME)
        if draft.day is None and draft.slot is None:
            return self._ask(draft, Asked.DAY_AND_SLOT, Template.ASK_DAY_AND_SLOT, ("days",))
        if draft.day is None:
            return self._ask(draft, Asked.DAY, Template.ASK_DAY, ("days", "slot"))
        if draft.slot is None:
            return self._ask(draft, Asked.SLOT, Template.ASK_SLOT, ("day",))
        return self._confirm(draft)

    def _address(self, draft: Draft) -> Decision:
        reading = self.reading
        rejected: tuple[str, Template] | None = None
        if reading.pincode is not None:
            if len(reading.pincode) != 6 or reading.pincode.startswith("0"):
                rejected = (reading.pincode, Template.BAD_PINCODE)
            elif self.turn.pincode_serviceable is False:
                rejected = (reading.pincode, Template.NOT_SERVICEABLE)
            else:
                draft = replace(draft, pincode=reading.pincode)
        if reading.address_line1:
            draft = replace(draft, line1=reading.address_line1)
        if reading.landmark:
            draft = replace(draft, landmark=reading.landmark)
        elif self.turn.draft.asked is Asked.LANDMARK and not reading.address_line1:
            # A bare answer to "is there a landmark?" is the landmark.
            draft = replace(draft, landmark=_bare_answer(self.turn.text))
        if (
            self.turn.draft.asked is Asked.HOUSE_NUMBER
            and not reading.address_line1
            and draft.line1 is not None
        ):
            house = _bare_answer(self.turn.text)
            if _DIGIT.search(house):
                draft = replace(draft, line1=f"{house}, {draft.line1}")

        if rejected is not None:
            pincode, template = rejected
            decision = self._say(
                S.COLLECTING, replace(draft, pincode=None, asked=Asked.PINCODE), template
            )
            return replace(decision, rejected_pincode=pincode)
        if draft.line1 is None:
            return self._ask(draft, Asked.ADDRESS, Template.ASK_ADDRESS)
        if not _DIGIT.search(draft.line1):
            return self._ask(draft, Asked.HOUSE_NUMBER, Template.ASK_HOUSE_NUMBER)
        if draft.pincode is None:
            return self._ask(draft, Asked.PINCODE, Template.ASK_PINCODE)
        if draft.landmark is None:
            template = Template.LANDMARK_NEEDED if draft.landmark_asked else Template.ASK_LANDMARK
            return self._ask(replace(draft, landmark_asked=True), Asked.LANDMARK, template)
        return self._confirm(draft)

    def _yes(self) -> Decision:
        """A yes that isn't answering a read-back: carry on with what we were asking."""
        draft = self.draft
        if draft.action is Action.ADDRESS_UPDATE or (
            draft.action is None and self.turn.reason is ReasonCode.ADDRESS_ISSUE
        ):
            return self._address(replace(draft, action=Action.ADDRESS_UPDATE))
        if draft.action in (None, Action.REATTEMPT):
            # "Do you still want it?" "Yes."
            return self._reattempt(replace(draft, action=Action.REATTEMPT))
        return self._confirm(draft)

    def _no(self) -> Decision:
        if self.turn.draft.asked is Asked.WANTS_IT:
            # "Do you still want it?" "No."
            return self._confirm(replace(self.draft, action=Action.RTO))
        steered = replace(self.draft, asked=Asked.NOTHING)
        return self._say(S.COLLECTING, steered, Template.SAFE_FALLBACK)

    def _unclear(self) -> Decision:
        unclear = self.turn.draft.unclear + 1
        if unclear >= MAX_UNCLEAR:
            return Decision(
                S.ESCALATED,
                replace(self.draft, unclear=unclear),
                (Reply(Template.HANDOFF),),
                needs_human=True,
                notes=("unclear",),
            )
        draft = replace(self.draft, unclear=unclear)
        if self.turn.draft.asked is Asked.CONFIRM and self.turn.state is S.CONFIRMING:
            again = self._confirm(draft)  # read it back again
            return replace(again, replies=(Reply(Template.UNCLEAR), *again.replies))
        follow = _REASK.get(self.turn.draft.asked) or Reply(Template.SAFE_FALLBACK)
        if follow.template is Template.SAFE_FALLBACK:
            draft = replace(draft, asked=Asked.NOTHING)
        return Decision(S.COLLECTING, draft, (Reply(Template.UNCLEAR), follow))

    @staticmethod
    def _handoff(draft: Draft, why: str) -> Decision:
        return Decision(
            S.ESCALATED,
            replace(draft, asked=Asked.NOTHING),
            (Reply(Template.HANDOFF),),
            needs_human=True,
            notes=(why,),
        )

    def _write(self) -> Decision:
        draft = replace(self.draft, asked=Asked.NOTHING)
        return Decision(S.WRITING_BACK, draft, write=draft.action, notes=("confirmed",))

    # Helpers

    def _refuse(self, action: Action) -> Decision:
        """The brand doesn't offer this. Someone who wants to return it still needs an answer,
        so a person is asked to look."""
        draft = replace(self.draft, action=None, asked=Asked.NOTHING)
        return Decision(
            S.COLLECTING,
            draft,
            (Reply(Template.NOT_ALLOWED),),
            needs_human=action is Action.RTO,
            notes=("not_allowed",),
        )

    def _confirm(self, draft: Draft) -> Decision:
        if draft.action is not None and draft.action not in self.turn.allowed:
            return self._refuse(draft.action)
        template = _CONFIRM[draft.action] if draft.action else Template.SAFE_FALLBACK
        if (
            draft.action is Action.ADDRESS_UPDATE
            and draft.pincode
            and not fits_city(draft.pincode, self.turn.city)
        ):
            template = Template.CONFIRM_ADDRESS_CHECK_PIN
        needs = {
            Action.REATTEMPT: ("day", "slot"),
            Action.ADDRESS_UPDATE: ("line1", "landmark", "pincode"),
            Action.PREPAID: ("amount",),
        }.get(draft.action, ()) if draft.action else ()  # fmt: skip
        draft = replace(draft, asked=Asked.CONFIRM)
        return Decision(S.CONFIRMING, draft, (Reply(template, needs),), notes=("proposed",))

    def _ask(
        self, draft: Draft, asked: Asked, template: Template, needs: tuple[str, ...] = ()
    ) -> Decision:
        return self._say(S.COLLECTING, replace(draft, asked=asked), template, needs)

    @staticmethod
    def _say(
        state: ConversationState, draft: Draft, template: Template, needs: tuple[str, ...] = ()
    ) -> Decision:
        return Decision(state, draft, (Reply(template, needs),))

    def _complete(self) -> bool:
        draft = self.draft
        if draft.action not in self.turn.allowed:
            return False
        match draft.action:
            case Action.REATTEMPT:
                return draft.day is not None and draft.slot is not None
            case Action.ADDRESS_UPDATE:
                return None not in (draft.line1, draft.pincode, draft.landmark)
            case Action.PREPAID | Action.RTO:
                return True
            case _:
                return False

    def _repeats_the_request(self) -> bool:
        """ "Yes cancel it" to "shall we return it?" is a yes."""
        same = {Intent.RTO: Action.RTO, Intent.PREPAID: Action.PREPAID}.get(self.reading.intent)
        return same is not None and same is self.draft.action and affirms(self.turn.text)

    def _gives_address(self) -> bool:
        reading = self.reading
        if reading.intent is Intent.ADDRESS_UPDATE:
            return True
        if reading.address_line1 or reading.pincode:
            return True
        # Bare answers to an address question: "Post Office", for "is there a landmark?"
        asked = self.turn.draft.asked
        return asked in (Asked.LANDMARK, Asked.HOUSE_NUMBER) and reading.intent in (
            Intent.UNCLEAR,
            Intent.ADDRESS_UPDATE,
        )

    def _gives_day_or_slot(self) -> bool:
        reading = self.reading
        return reading.day_offset is not None or reading.slot is not None or reading.out_of_hours

    def _gives_address_details(self) -> bool:
        reading = self.reading
        return bool(reading.address_line1 or reading.pincode or reading.landmark)

    def _address_known(self) -> bool:
        return self.draft.line1 is not None and self.draft.pincode is not None


_CONFIRM = {
    Action.REATTEMPT: Template.CONFIRM_REATTEMPT,
    Action.ADDRESS_UPDATE: Template.CONFIRM_ADDRESS,
    Action.PREPAID: Template.CONFIRM_PREPAID,
    Action.RTO: Template.CONFIRM_RTO,
}
_REASK = {
    Asked.DAY_AND_SLOT: Reply(Template.ASK_DAY_AND_SLOT, ("days",)),
    Asked.DAY: Reply(Template.ASK_DAY, ("days", "slot")),
    Asked.SLOT: Reply(Template.ASK_SLOT, ("day",)),
    Asked.ADDRESS: Reply(Template.ASK_ADDRESS),
    Asked.HOUSE_NUMBER: Reply(Template.ASK_HOUSE_NUMBER),
    Asked.PINCODE: Reply(Template.ASK_PINCODE),
    Asked.LANDMARK: Reply(Template.ASK_LANDMARK),
}

# The question each opener asks.
OPENING: dict[ReasonCode, tuple[Template, Asked]] = {
    ReasonCode.CUSTOMER_NOT_REACHABLE: (Template.OPEN_NOT_REACHABLE, Asked.WANTS_IT),
    ReasonCode.ADDRESS_ISSUE: (Template.OPEN_ADDRESS, Asked.ADDRESS),
    ReasonCode.FUTURE_DELIVERY_REQUESTED: (Template.OPEN_FUTURE, Asked.DAY_AND_SLOT),
    ReasonCode.CUSTOMER_REFUSED: (Template.OPEN_REFUSED, Asked.WANTS_IT),
    ReasonCode.COD_NOT_READY: (Template.OPEN_COD, Asked.NOTHING),
}


def _bare_answer(text: str) -> str:
    cleaned = text.strip().strip(".!").strip()
    for prefix in ("near ", "landmark ", "landmark: ", "landmark is "):
        if cleaned.lower().startswith(prefix):
            cleaned = cleaned[len(prefix) :].strip()
    return cleaned[:120]
