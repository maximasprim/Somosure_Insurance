"""When an insurer should open for a quote request ("quote scope").

Some insurers only want certain business online. AMACO, for example, may be wanted for PSV vehicles and for Third
Party covers only, and not for private or commercial comprehensive. This is a per-insurer setting, edited by staff
(see app/api/v1/admin_rate_cards.py), that the quote service consults before it asks the insurer for a price.

The setting is a table: which cover types the insurer opens for, for each kind of vehicle.

    {"open_for": {"psv": ["comprehensive", "tpo"], "private": ["tpo"], "commercial": ["tpo"], "specialised": ["tpo"]}}

* No setting at all (NULL, the default for every insurer) means open for everything - exactly how every insurer
  behaved before this existed, so nothing changes until a setting is saved.
* It only governs motor requests. Other products carry no vehicle or cover type, so they are never restricted.
* The request is classified the way the pricing engine classifies it (see rate_card_engine.resolve_vehicle_class_code
  and resolve_cover_type), so "closed" here never disagrees with what would have been priced. In particular an
  explicit `vehicle_class` answer, which the engine lets override `usage`, is honoured.
* An insurer that is closed for a request simply sits out. That is a decision, not a failure: the customer is not
  told anything was "temporarily unavailable".
* A stored setting that does not look right is ignored (the insurer stays open) rather than silently shutting an
  insurer out of every quote.
"""

from typing import Any

from app.services.rate_card_engine import resolve_cover_type

VEHICLE_GROUPS = ("private", "commercial", "psv", "specialised")
COVER_TYPES = ("comprehensive", "tpo")

VEHICLE_GROUP_LABELS = {
    "private": "Private",
    "commercial": "Commercial",
    "psv": "PSV",
    "specialised": "Specialised vehicles",
}
COVER_TYPE_LABELS = {"comprehensive": "Comprehensive", "tpo": "Third party"}


def vehicle_group_of(answers: dict[str, Any]) -> str:
    """Private, commercial, PSV, or specialised (school bus, motorcycle, tractor, driving school, motor trade ...)."""
    explicit = str(answers.get("vehicle_class") or "").strip().lower()
    if explicit:  # the engine prices the class that was picked, whatever `usage` says
        if explicit.startswith("psv"):
            return "psv"
        if explicit.startswith("motor_private"):
            return "private"
        if "commercial" in explicit:  # motor_commercial_*, merchant_commercial_hybrid, commercial_hybrid ...
            return "commercial"
        return "specialised"

    usage = str(answers.get("usage") or "private").strip().lower()
    if usage in ("psv", "commercial"):
        return usage
    return "private"  # the engine treats anything else as a private car, so does this


def stored_table(scope: Any) -> dict[str, list[str]] | None:
    """The table from a stored setting, or None when there is no (usable) restriction."""
    if not isinstance(scope, dict):
        return None
    table = scope.get("open_for")
    if not isinstance(table, dict) or not table:
        return None
    return {str(group): [str(c) for c in covers] for group, covers in table.items() if isinstance(covers, list)}


def provider_opens_for(scope: Any, category: str, answers: dict[str, Any]) -> bool:
    """True when an insurer with this setting should be asked for a quote for this request."""
    if category != "motor":
        return True
    table = stored_table(scope)
    if table is None:
        return True
    return resolve_cover_type(answers) in table.get(vehicle_group_of(answers), [])


def closed_reason(scope: Any, category: str, answers: dict[str, Any]) -> str | None:
    """Why an insurer is closed for this request, in words for staff - or None when it is open."""
    if provider_opens_for(scope, category, answers):
        return None
    group = VEHICLE_GROUP_LABELS[vehicle_group_of(answers)]
    cover = COVER_TYPE_LABELS[resolve_cover_type(answers)]
    return f"This insurer is not set to open for {group.lower()} {cover.lower()} requests, so customers will not see it."
