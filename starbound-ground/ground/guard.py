"""No-spend guard. ON by default; set GROUND_ALLOW_SPEND=1 to lift it.

Only action kinds known to cost $0 may be sent. Everything else (buying,
building, launching, packing kits, credit, bids, escrowed contracts/orders,
repairs, depot fuel, power subscriptions) is refused before it leaves this
machine. Metered HITL test stands are refused in the client.
"""

from __future__ import annotations

import os
from typing import Any

FREE_KINDS = {
    "set_trusted_peers", "set_policy", "set_peering_policy", "set_utility_tariff", "set_earth_pad_tariff",
    "upload_flight_software", "bind_flight_software", "delete_flight_software",
    "upload_site_autonomy", "bind_site_autonomy", "delete_site_autonomy", "delete_blueprint",
    "cancel_queued_command", "cancel_market_order", "cancel_p2p_proposal", "cancel_listing",
    "publish_service_listing", "send_comms",
}


def spend_allowed() -> bool:
    return os.getenv("GROUND_ALLOW_SPEND", "") == "1"


# Accepting a contract is allowed ONLY from the license seller, which has
# already checked that the terms are a software_license for our own program
# and that the buyer's escrowed payment meets our price (we receive money).
SELLER_ORIGIN = "license-seller"
SELLER_KINDS = {"accept_p2p_contract"}


def approved_origin() -> str:
    """A single user-approved mission may spend; it enforces its own budget and cash floor."""
    return os.getenv("GROUND_APPROVED_ORIGIN", "")


def no_spend_verifier(actions: list[dict[str, Any]], _store: Any, origin: str = "") -> list[str]:
    if spend_allowed():
        return []
    if origin and origin == approved_origin():
        return []
    allowed = FREE_KINDS | (SELLER_KINDS if origin == SELLER_ORIGIN else set())
    return [f"NO_SPEND_MODE: '{a.get('kind')}' may cost money" for a in actions if a.get("kind") not in allowed]
