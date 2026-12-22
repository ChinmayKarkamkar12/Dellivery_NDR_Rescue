"""Does a pincode plausibly belong to the shipment's city? A hint for the read-back, nothing more.

The first two digits of an Indian pincode name its postal region. Serviceability always comes
from the TMS (`GET /v1/pincodes/{pincode}`); this only catches "560038" given for a Mumbai
parcel, so the read-back can ask the customer to check it. Unknown cities are never flagged.
Neighbouring regions are grouped (Delhi with its NCR suburbs, Telangana with Andhra Pradesh,
Bihar with Jharkhand), so a true answer is never questioned.
"""

_REGION_PREFIXES: dict[str, set[str]] = {
    "delhi_ncr": {"11", "12", "13", "20"},
    "uttar_pradesh": {f"{n}" for n in range(20, 29)},
    "rajasthan": {f"{n}" for n in range(30, 35)},
    "gujarat": {f"{n}" for n in range(36, 40)},
    "maharashtra": {f"{n}" for n in range(40, 45)},
    "madhya_pradesh": {f"{n}" for n in range(45, 50)},
    "telangana_andhra": {f"{n}" for n in range(50, 54)},
    "karnataka": {f"{n}" for n in range(56, 60)},
    "tamil_nadu": {f"{n}" for n in range(60, 65)},
    "kerala": {f"{n}" for n in range(67, 70)},
    "west_bengal": {f"{n}" for n in range(70, 75)},
    "odisha": {"75", "76", "77"},
    "bihar_jharkhand": {f"{n}" for n in range(80, 86)},
}
_CITY_REGION: dict[str, str] = {
    "delhi": "delhi_ncr", "new delhi": "delhi_ncr", "gurgaon": "delhi_ncr",
    "gurugram": "delhi_ncr", "noida": "delhi_ncr",
    "lucknow": "uttar_pradesh", "kanpur": "uttar_pradesh", "varanasi": "uttar_pradesh",
    "jaipur": "rajasthan", "jodhpur": "rajasthan",
    "ahmedabad": "gujarat", "surat": "gujarat",
    "mumbai": "maharashtra", "pune": "maharashtra", "nagpur": "maharashtra",
    "thane": "maharashtra",
    "indore": "madhya_pradesh", "bhopal": "madhya_pradesh",
    "hyderabad": "telangana_andhra", "secunderabad": "telangana_andhra",
    "visakhapatnam": "telangana_andhra", "vijayawada": "telangana_andhra",
    "bengaluru": "karnataka", "bangalore": "karnataka", "mysuru": "karnataka",
    "mysore": "karnataka",
    "chennai": "tamil_nadu", "coimbatore": "tamil_nadu", "madurai": "tamil_nadu",
    "kochi": "kerala", "thiruvananthapuram": "kerala",
    "kolkata": "west_bengal",
    "bhubaneswar": "odisha",
    "patna": "bihar_jharkhand", "ranchi": "bihar_jharkhand",
}  # fmt: skip


def fits_city(pincode: str, city: str | None) -> bool:
    """False only when the city is known and the pincode is from another region."""
    region = _CITY_REGION.get((city or "").strip().lower())
    if region is None or len(pincode) != 6:
        return True
    return pincode[:2] in _REGION_PREFIXES[region]
