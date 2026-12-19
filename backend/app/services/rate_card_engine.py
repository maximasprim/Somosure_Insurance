"""Computes a real premium from a provider's configured rate card (see
app/models/rate_card.py) rather than calling a live insurer API. Used by
RateCardAdapter (app/providers/rate_card_adapter.py) for any provider
whose integration_mode is "rate_card" - currently AMACO and Pioneer
Insurance Kenya, seeded from real published rate cards (see
app/db/rate_card_seed_data.py and docs/RATE_CARDS.md).

Kept independent of the provider adapter interface so it can be unit
tested directly (backend/tests/test_rate_card_engine.py) without going
through the full quote-request flow.
"""

import math
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.provider import InsuranceProvider
from app.models.rate_card import (
    RateCardExcess,
    RateCardExtension,
    RateCardFreeBenefit,
    RateCardTier,
    RateCardVehicleClass,
    RateCardVehicleGroup,
)
from app.services import motor_terms

# Kenyan motor insurance statutory levies (industry-standard, not
# insurer-specific): Policyholders Compensation Fund 0.25% of gross
# premium, IRA Training Levy 0.20% of gross premium, and a flat Kshs. 40
# stamp duty per new policy - the same Kshs. 40 figure AMACO's PSV TPO
# schedule and Pioneer's rate sheet both call out explicitly.
PHCF_RATE = Decimal("0.0025")
TRAINING_LEVY_RATE = Decimal("0.0020")
STAMP_DUTY = Decimal("40.00")

TWO_PLACES = Decimal("0.01")


class RateCardIneligible(Exception):
    """Raised when a vehicle falls outside a class's configured
    comprehensive eligibility limits (min sum insured / max vehicle age)
    and that class's comprehensive_ineligible_action is "decline". The
    default action, "downgrade_to_tpo", never raises this - it re-prices
    as Third Party Only instead (see compute_motor_premium)."""

    def __init__(self, reasons: list[str]):
        self.reasons = reasons
        super().__init__("; ".join(reasons))


class RateCardNotConfigured(Exception):
    """Raised when the requested product/vehicle class/cover type has no
    rate card data for this provider yet - a genuine "we don't have that
    priced" rather than a bug. Callers (RateCardAdapter) let this surface
    as a normal per-provider quote failure, exactly like a provider whose
    live API happened to be down (see quote_service.request_quotes)."""


def _to_decimal(value: Any, default: str = "0") -> Decimal:
    if value is None or value == "":
        return Decimal(default)
    return Decimal(str(value))


def resolve_vehicle_class_code(product_category: str, answers: dict[str, Any]) -> str:
    """Maps the quote form's answers to a canonical rate-card class code
    (docs/RATE_CARDS.md has the full list). An explicit `vehicle_class`
    answer always wins - it's what the frontend's class picker sends once
    the customer has narrowed down usage/PSV type - falling back to a
    coarse default from `usage`/`psv_type` for older/simpler callers.
    """
    explicit = answers.get("vehicle_class")
    if explicit:
        return explicit

    if product_category != "motor":
        # Only motor is seeded today; a future medical/life/travel rate
        # card would need its own resolver, not this motor-specific one.
        raise RateCardNotConfigured(
            f"No vehicle_class given and no default class-resolution rule exists for product "
            f"category '{product_category}' yet."
        )

    usage = (answers.get("usage") or "private").lower()
    if usage == "psv":
        psv_type = (answers.get("psv_type") or "taxi_online").lower()
        return {
            "taxi_yellow": "psv_taxi",
            "taxi_chauffeur": "psv_taxi",
            "taxi_online": "psv_taxi",
            "tour_van": "psv_tour_vehicle",
            "matatu": "psv_matatu_bus",
            "bus": "psv_matatu_bus",
            "tuktuk": "psv_tuktuk",
        }.get(psv_type, "psv_taxi")

    if usage == "commercial":
        return "motor_commercial_general_cartage"

    return "motor_private"


def resolve_cover_type(answers: dict[str, Any]) -> str:
    cover_type = (answers.get("cover_type") or "comprehensive").lower()
    return "comprehensive" if cover_type == "comprehensive" else "tpo"


def _select_tier(
    tiers: list[RateCardTier], answers: dict[str, Any], group_code: str | None = None
) -> tuple[RateCardTier, list[str]]:
    """Picks the tier for this request. Vehicles in a make/model group the insurer rates differently (see
    RateCardVehicleGroup) use that group's tiers when one covers their value band; everything else - and any
    value the group has no tier for - uses the ungrouped tiers exactly as before groups existed."""
    if group_code:
        grouped = [t for t in tiers if t.risk_group == group_code]
        if grouped:
            tier, notes = _pick_tier(grouped, answers, strict=True)
            if tier is not None:
                return tier, notes
    return _pick_tier([t for t in tiers if not t.risk_group] or tiers, answers)


def _pick_tier(
    tiers: list[RateCardTier], answers: dict[str, Any], strict: bool = False
) -> tuple[RateCardTier | None, list[str]]:
    """Picks the one tier that matches the request's band value. Returns
    the tier plus a list of human-readable assumption notes (e.g. "no
    tonnage given, used lightest band") so the caller can surface them in
    the quote's coverage/metadata rather than silently guessing. With
    `strict`, a value outside every band returns no tier instead of the nearest one.
    """
    notes: list[str] = []
    band_unit = tiers[0].band_unit

    if band_unit == "none":
        return tiers[0], notes

    if band_unit == "subtype":
        subtype = answers.get("vehicle_subtype")
        for tier in tiers:
            if tier.subtype_key == subtype:
                return tier, notes
        default_tier = tiers[0]
        notes.append(
            f"No vehicle_subtype given (or '{subtype}' not recognised for this class); "
            f"defaulted to '{default_tier.subtype_key}'. Provide vehicle_subtype for an exact quote."
        )
        return default_tier, notes

    field_by_unit = {"sum_insured": "value", "tonnes": "tonnage", "passengers": "seating_capacity"}
    field_name = field_by_unit.get(band_unit)
    raw_value = answers.get(field_name)
    if raw_value in (None, ""):
        notes.append(f"No '{field_name}' given for a {band_unit}-banded class; used the lowest configured band.")
        value = tiers[0].min_value or Decimal("0")
    else:
        value = _to_decimal(raw_value)

    for tier in sorted(tiers, key=lambda t: (t.min_value if t.min_value is not None else Decimal("-1"))):
        lo = tier.min_value if tier.min_value is not None else Decimal("-Infinity")
        hi = tier.max_value if tier.max_value is not None else Decimal("Infinity")
        if lo <= value <= hi:
            return tier, notes

    if strict:
        return None, notes

    # Value falls outside every configured band (e.g. below the lowest
    # minimum) - use the nearest band rather than failing the whole quote,
    # but say so plainly.
    nearest = min(tiers, key=lambda t: abs((t.min_value or Decimal("0")) - value))
    notes.append(
        f"{field_name}={value} falls outside every configured {band_unit} band for this class; "
        f"used the nearest configured band ('{nearest.label or nearest.id}'). Add a wider band via the admin API."
    )
    return nearest, notes


def _tier_amount(tier: RateCardTier, sum_insured: Decimal, tonnage: Decimal | None = None) -> Decimal:
    if tier.rate_percent is not None:
        amount = sum_insured * (tier.rate_percent / Decimal("100"))
    else:
        amount = tier.flat_amount or Decimal("0")
    if tier.min_premium is not None:
        amount = max(amount, tier.min_premium)
    # "25,000 + 500 for every additional tonne" (CIC, general cartage over 30 tonnes): the extra is charged for
    # each started tonne above the tier's threshold. A tier without these fields adds nothing.
    if tier.per_unit_amount and tier.per_unit_above is not None and tonnage is not None and tonnage > tier.per_unit_above:
        amount += tier.per_unit_amount * Decimal(math.ceil(tonnage - tier.per_unit_above))
    return amount


def _in_band(row: Any, value: Decimal) -> bool:
    """Does this row's optional value band (min/max sum insured, both inclusive) contain the value?"""
    low, high = getattr(row, "min_sum_insured", None), getattr(row, "max_sum_insured", None)
    return (low is None or value >= low) and (high is None or value <= high)


def _pick_by_code(rows: list[Any], class_id: Any, value: Decimal) -> dict[str, Any]:
    """One row per code for a vehicle of this value. A class's own rows for a code override the provider-wide
    ones (as they always have); within the winning set the row whose value band contains the vehicle is used, so
    the same code can carry different prices for different bands. A code the class defines but has no band for at
    this value is not offered - the class's word is final."""
    class_rows: dict[str, list[Any]] = {}
    wide_rows: dict[str, list[Any]] = {}
    for row in rows:
        if row.vehicle_class_id == class_id:
            class_rows.setdefault(row.code, []).append(row)
        elif row.vehicle_class_id is None:
            wide_rows.setdefault(row.code, []).append(row)
    chosen: dict[str, Any] = {}
    for code in set(class_rows) | set(wide_rows):
        for row in class_rows.get(code) or wide_rows.get(code) or []:
            if _in_band(row, value):
                chosen[code] = row
                break
    return chosen


async def _resolve_group(db: AsyncSession, provider_id: Any, answers: dict[str, Any]) -> RateCardVehicleGroup | None:
    """The make/model group (if any) this provider rates the vehicle in, from the form's `make` and `model`."""
    make = str(answers.get("make") or "").strip().lower()
    if not make:
        return None
    model = str(answers.get("model") or "").strip().lower()
    groups = (
        await db.scalars(
            select(RateCardVehicleGroup).where(RateCardVehicleGroup.provider_id == provider_id).order_by(RateCardVehicleGroup.code)
        )
    ).all()
    for group in groups:
        if make in {str(m).strip().lower() for m in (group.makes or [])}:
            return group
        for pair in group.models or []:
            pair_make, _, pair_model = str(pair).lower().partition("|")
            pair_model = pair_model.strip()
            if pair_make.strip() == make and pair_model and (model == pair_model or model.startswith(pair_model + " ")):
                return group
    return None


@dataclass
class RateCardQuoteBreakdown:
    vehicle_class_label: str
    cover_type: str
    base_premium: Decimal
    extensions: list[dict[str, Any]] = field(default_factory=list)
    extensions_total: Decimal = Decimal("0")
    phcf: Decimal = Decimal("0")
    training_levy: Decimal = Decimal("0")
    stamp_duty: Decimal = Decimal("0")
    total: Decimal = Decimal("0")
    excesses: list[dict[str, Any]] = field(default_factory=list)
    # Every add-on this provider offers for this vehicle, priced for it, so the customer can tick
    # what they want on the quote page. Display only - the quote's own price uses `extensions`.
    optional_extensions: list[dict[str, Any]] = field(default_factory=list)
    free_benefits: list[dict[str, Any]] = field(default_factory=list)
    payment_plans: list[dict[str, Any]] = field(default_factory=list)
    data_confidence: str = "verified"
    source_document: str | None = None
    assumptions: list[str] = field(default_factory=list)


async def _load_tiers(db: AsyncSession, vehicle_class_id, cover_type: str) -> list[RateCardTier]:
    return list(
        (
            await db.scalars(
                select(RateCardTier)
                .where(RateCardTier.vehicle_class_id == vehicle_class_id, RateCardTier.cover_type == cover_type)
                .order_by(RateCardTier.tier_order)
            )
        ).all()
    )


async def compute_motor_premium(
    db: AsyncSession, provider_id: str, answers: dict[str, Any]
) -> RateCardQuoteBreakdown:
    class_code = resolve_vehicle_class_code("motor", answers)
    cover_type = resolve_cover_type(answers)

    vehicle_class = await db.scalar(
        select(RateCardVehicleClass).where(
            RateCardVehicleClass.provider_id == provider_id,
            RateCardVehicleClass.code == class_code,
            RateCardVehicleClass.is_active.is_(True),
        )
    )
    if not vehicle_class:
        raise RateCardNotConfigured(f"No active '{class_code}' vehicle class configured for this provider.")

    assumptions: list[str] = []

    if vehicle_class.psv_types and str(answers.get("usage") or "").lower() == "psv":
        psv_type = str(answers.get("psv_type") or "taxi_online").lower()
        if psv_type not in {str(t).lower() for t in vehicle_class.psv_types}:
            raise RateCardNotConfigured(
                f"'{vehicle_class.label}' is priced for {', '.join(vehicle_class.psv_types)} only; "
                f"'{psv_type}' vehicles are quoted by this insurer on referral."
            )

    group = await _resolve_group(db, provider_id, answers)
    max_age = vehicle_class.max_vehicle_age_years
    if group is not None and group.max_vehicle_age_years is not None:
        max_age = group.max_vehicle_age_years if max_age is None else min(max_age, group.max_vehicle_age_years)

    # Comprehensive eligibility (spec: comprehensive only for vehicles up
    # to the broker's configured max age, and a broker-configured minimum
    # sum insured). Only enforced when the class has actually been
    # configured with one of these limits - a class left at the column
    # defaults (both NULL) prices exactly as it always has.
    if cover_type == "comprehensive" and (vehicle_class.min_sum_insured is not None or max_age is not None):
        sum_insured_for_check = _to_decimal(answers.get("value"))
        eligibility = motor_terms.check_comprehensive_eligibility(
            sum_insured=sum_insured_for_check,
            vehicle_year=answers.get("year"),
            min_sum_insured=vehicle_class.min_sum_insured,
            max_vehicle_age_years=max_age,
            today=date.today(),
        )
        assumptions.extend(eligibility.unchecked)
        if not eligibility.eligible:
            if vehicle_class.comprehensive_ineligible_action == "decline":
                raise RateCardIneligible(eligibility.reasons)
            cover_type = "tpo"
            assumptions.append(
                "Comprehensive cover is not available for this vehicle, so this quote is priced as Third "
                "Party Only instead: " + " ".join(eligibility.reasons)
            )

    tiers = await _load_tiers(db, vehicle_class.id, cover_type)
    if not tiers:
        raise RateCardNotConfigured(
            f"'{vehicle_class.label}' has no {cover_type} rates configured for this provider yet."
        )

    tier, tier_assumptions = _select_tier(tiers, answers, group.code if group else None)
    if tier.refer:
        raise RateCardNotConfigured(
            f"'{vehicle_class.label}': this vehicle or value is quoted by the insurer on referral - "
            "no online price is given."
        )
    assumptions.extend(tier_assumptions)
    sum_insured = _to_decimal(answers.get("value"))
    tonnage = _to_decimal(answers.get("tonnage")) if answers.get("tonnage") not in (None, "") else None
    base_premium = _tier_amount(tier, sum_insured, tonnage)

    # Third Party Only is the insurer's one standard price: no add-ons to pick, no excess to tick or untick, and
    # only the statutory levies and stamp duty on top. (Priced this way too when a comprehensive request was
    # downgraded to TPO above, so those customers see exactly the same thing.)
    is_tpo = cover_type == "tpo"

    if answers.get("cover_type") == "third_party_fire_theft" and cover_type == "tpo":
        assumptions.append(
            "Third Party, Fire & Theft priced as Third Party Only - the source rate card has no separate "
            "fire-and-theft loading for this class."
        )

    extensions_breakdown: list[dict[str, Any]] = []
    extensions_total = Decimal("0")
    requested_extensions = answers.get("extensions") or []
    if is_tpo and requested_extensions:
        assumptions.append("Extra benefits are not available on Third Party Only cover, so none were added.")
        requested_extensions = []
    if requested_extensions:
        rows = (
            await db.scalars(
                select(RateCardExtension).where(
                    RateCardExtension.provider_id == provider_id,
                    RateCardExtension.code.in_(requested_extensions),
                )
            )
        ).all()
        # Prefer a class-specific override over the provider-wide default for the same code, and within that the
        # row whose value band contains this vehicle.
        by_code = _pick_by_code(list(rows), vehicle_class.id, sum_insured)

        for code in requested_extensions:
            ext = by_code.get(code)
            if ext is not None and ext.included and not ext.disabled:
                continue  # already part of the premium - nothing to add or charge
            if not ext or ext.disabled:
                assumptions.append(f"Requested extension '{code}' is not configured for this provider - skipped.")
                continue
            if ext.basis == "percent_of_sum_insured":
                amount = sum_insured * ((ext.rate_percent or Decimal("0")) / Decimal("100"))
                amount = max(amount, ext.min_amount or Decimal("0"))
            elif ext.basis == "per_person":
                passengers = _to_decimal(answers.get("seating_capacity"), default="1")
                amount = (ext.flat_amount or Decimal("0")) * passengers
            else:
                amount = ext.flat_amount or Decimal("0")
            extensions_total += amount
            entry = {"code": ext.code, "label": ext.label, "amount": str(amount.quantize(TWO_PLACES))}
            if ext.limit_label or ext.limit_amount is not None:
                entry["limit_label"] = ext.limit_label or f"Up to KES {ext.limit_amount:,.0f}"
            extensions_breakdown.append(entry)

    # What else this provider offers for this class, priced for THIS vehicle (display only). Same
    # class-override-beats-provider-wide convention as above.
    offered_rows = (
        []
        if is_tpo  # nothing to offer on Third Party Only: not add-ons, not excess protectors
        else (await db.scalars(select(RateCardExtension).where(RateCardExtension.provider_id == provider_id))).all()
    )
    offered_by_code = _pick_by_code(list(offered_rows), vehicle_class.id, sum_insured)
    chosen_codes = {e["code"] for e in extensions_breakdown}
    optional_extensions: list[dict[str, Any]] = []
    included_benefits: list[dict[str, Any]] = []
    for code, ext in sorted(offered_by_code.items(), key=lambda kv: kv[1].label):
        if ext.disabled:
            continue  # the insurer does not offer this for this class
        if ext.included:
            # "Inclusive of excess protector and PVT": part of the premium, so shown as included, never as an add-on.
            included_benefits.append(
                {
                    "code": code,
                    "label": f"{ext.label} (included)",
                    "limit_label": ext.limit_label or (f"Up to KES {ext.limit_amount:,.0f}" if ext.limit_amount is not None else None),
                    "top_up_note": ext.notes,
                }
            )
            continue
        is_excess_protector = code.startswith("excess_protector")
        if is_excess_protector and cover_type == "tpo":
            continue  # nothing to protect on a Third Party Only quote
        offered_amount = motor_terms.extension_amount(
            basis=ext.basis,
            rate_percent=ext.rate_percent,
            flat_amount=ext.flat_amount,
            min_amount=ext.min_amount,
            sum_insured=sum_insured,
            seating_capacity=answers.get("seating_capacity"),
        )
        offer = {
            "code": code,
            "label": ext.label,
            "amount": str(offered_amount.quantize(TWO_PLACES)),
            "selected": code in chosen_codes,
            "kind": "excess_protector" if is_excess_protector else "extra",
        }
        if ext.limit_label or ext.limit_amount is not None:
            offer["limit_label"] = ext.limit_label or f"Up to KES {ext.limit_amount:,.0f}"
        optional_extensions.append(offer)

    subtotal = base_premium + extensions_total
    phcf = (subtotal * PHCF_RATE).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    training_levy = (subtotal * TRAINING_LEVY_RATE).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    total = (subtotal + phcf + training_levy + STAMP_DUTY).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

    excess_rows = (
        await db.scalars(select(RateCardExcess).where(RateCardExcess.vehicle_class_id == vehicle_class.id))
    ).all()
    # Where an excess depends on the vehicle's size (CIC: 20,000 up to 20 tonnes, 30,000 over), show the one that
    # applies to this vehicle rather than every band.
    excess_rows = [r for r in excess_rows if motor_terms.excess_applies(r.min_tonnes, r.max_tonnes, tonnage)]
    if is_tpo:
        # A Third Party Only policy has no own-damage, theft or driver-age excesses to choose between - just the
        # insurer's standard third-party amount for this type and use of vehicle (property damage first).
        excess_rows = sorted(
            (r for r in excess_rows if motor_terms.is_third_party_peril(r.peril)),
            key=lambda r: (r.peril != "third_party_property_damage", r.peril),
        )
    excesses = [
        {
            "peril": row.peril,
            "label": row.label
            or (f"{row.rate_percent}% of sum insured, min Kshs. {row.min_amount}" if row.rate_percent else str(row.flat_amount)),
            **({"standard": True} if is_tpo else {}),
        }
        for row in excess_rows
    ]

    # Included ("free") benefits for display alongside the quote - never
    # priced. Same class-override-beats-provider-wide convention as
    # extensions above, filtered to the cover type actually being priced
    # (which may have changed above if this vehicle was downgraded to TPO).
    free_rows = (
        await db.scalars(
            select(RateCardFreeBenefit).where(
                RateCardFreeBenefit.provider_id == provider_id,
                RateCardFreeBenefit.cover_type == cover_type,
                RateCardFreeBenefit.is_active.is_(True),
            )
        )
    ).all()
    free_by_code = _pick_by_code(list(free_rows), vehicle_class.id, sum_insured)
    free_benefits = sorted(
        [
            {
                "code": row.code,
                "label": row.label,
                "limit_label": row.limit_label or (f"Up to KES {row.limit_amount:,.0f}" if row.limit_amount is not None else None),
                "top_up_note": row.top_up_note,
            }
            for row in free_by_code.values()
        ]
        + included_benefits,
        key=lambda b: b["label"],
    )

    # Broker-configured payment plans (pay in full / deposit + instalments
    # / straight monthly with a sticker per payment), priced against the
    # final total for this quote. Empty when the broker hasn't configured
    # any - the customer then only sees "pay in full", same as before this
    # field existed.
    provider_row = await db.get(InsuranceProvider, provider_id)
    configured_plans = (provider_row.payment_plans or {}).get("plans") if provider_row else None
    # Third Party Only is never paid for the year up front: each payment buys a one-month sticker.
    payment_plans = (
        motor_terms.build_tpo_options(configured_plans, total)
        if is_tpo
        else motor_terms.build_all_options(configured_plans, total, cover_type)
    )

    return RateCardQuoteBreakdown(
        vehicle_class_label=vehicle_class.label,
        cover_type=cover_type,
        base_premium=base_premium.quantize(TWO_PLACES),
        extensions=extensions_breakdown,
        extensions_total=extensions_total.quantize(TWO_PLACES),
        phcf=phcf,
        training_levy=training_levy,
        stamp_duty=STAMP_DUTY,
        total=total,
        free_benefits=free_benefits,
        payment_plans=payment_plans,
        excesses=excesses,
        optional_extensions=optional_extensions,
        data_confidence=vehicle_class.data_confidence,
        source_document=vehicle_class.source_document,
        assumptions=assumptions,
    )
