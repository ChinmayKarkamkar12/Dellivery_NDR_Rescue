import pytest

from app.safety.masking import mask_pii


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("call 9876543210 please", "call [PHONE] please"),
        ("my number is +91 98765 43210", "my number is [PHONE]"),
        ("whatsapp 098765-43210", "whatsapp [PHONE]"),
        ("mail me at a.person+x@example.co.in", "mail me at [EMAIL]"),
        ("pincode 560038", "pincode [NUMBER]"),
        ("kal shaam ko bhejo", "kal shaam ko bhejo"),
        ("Yes, correct", "Yes, correct"),
        ("Haan, kal subah", "Haan, kal subah"),
    ],
)
def test_mask(text: str, expected: str) -> None:
    assert mask_pii(text) == expected


def test_known_details_and_address_shaped_parts_are_masked() -> None:
    text = "Address galat hai. Flat 9, Rose Villa, Green Park, Hanuman mandir ke paas, pin 110016"
    masked = mask_pii(text, known=["Flat 9, Rose Villa, Green Park", "Hanuman mandir"])
    for secret in ("Flat 9", "Rose Villa", "Green Park", "Hanuman", "110016"):
        assert secret not in masked
    assert masked.startswith("Address galat hai.")


def test_address_parts_are_masked_even_when_the_rules_missed_them() -> None:
    masked = mask_pii("send to 14 Lake Road, Sector 5, Dwarka")
    for secret in ("14 Lake", "Sector 5"):
        assert secret not in masked
