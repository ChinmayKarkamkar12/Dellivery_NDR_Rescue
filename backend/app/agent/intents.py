from enum import StrEnum


class Intent(StrEnum):
    """What a customer message asks for. The policy engine, not the LLM, acts on it."""

    REATTEMPT = "reattempt"  # wants the parcel delivered again
    ADDRESS_UPDATE = "address_update"  # gives or corrects the address or pincode
    PREPAID = "prepaid"  # wants to pay online instead of cash
    RTO = "rto"  # doesn't want it, never ordered it, wants it cancelled
    CONFIRM_YES = "confirm_yes"
    CONFIRM_NO = "confirm_no"
    DISCOUNT = "discount"  # asks for a discount, refund or compensation
    OFF_TOPIC = "off_topic"
    OPT_OUT = "opt_out"  # asks us to stop messaging: only the LLM says this, as a second net
    UNCLEAR = "unclear"
