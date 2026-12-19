"""Configurable rate-card engine (spec-extension, Sep 2026).

Real insurers/brokers don't all expose an API yet, but several have
published rate cards (PDF rating guides circulated to agents) with real,
current pricing. This module lets an admin type those rate cards into the
database - per provider, per product category, per vehicle/risk class - so
`RateCardAdapter` (app/providers/rate_card_adapter.py) can compute a real
premium from real published rates without needing a live API integration.

Nothing here is mock data: every row traces back to a specific rate card
document (`source_document` on RateCardVehicleClass). Where a source
document was hard to parse cleanly, `data_confidence="needs_review"` says
so explicitly rather than presenting a guess as certain - the same
honesty rule the rest of this codebase applies to `is_mock`.

Adding a new broker later is a data operation, not a code change: create
an InsuranceProvider row with integration_mode="rate_card", then use the
admin API (app/api/v1/admin_rate_cards.py) to add its classes/tiers/
extensions/excesses. The registry (app/providers/registry.py) only needs
one new line mapping the provider's name to RateCardAdapter.
"""

import uuid
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class RateCardVehicleClass(Base):
    """One insurable risk class for one provider, e.g. "AMACO's Motor
    Private (070)" or "Pioneer's PSV Taxi - Online". `code` is a canonical,
    provider-agnostic identifier (see docs/RATE_CARDS.md for the full
    list) - the same code means the same kind of risk across every
    provider, so the quote engine can ask every rate-card provider for
    "motor_private" and get back each one's own numbers for it.

    Despite the name, `product_category` is NOT hardcoded to motor - it's
    a free string matching InsuranceProduct.category (motor, medical,
    life, travel, home, business, personal_accident, ...) so a future
    broker's medical or travel rate card slots in without a schema change.
    Only motor is seeded today because that's the only rate card data
    supplied so far.
    """

    __tablename__ = "rate_card_vehicle_classes"
    __table_args__ = (UniqueConstraint("provider_id", "code", name="uq_rate_card_class_provider_code"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("insurance_providers.id"), nullable=False)

    product_category: Mapped[str] = mapped_column(String(30), default="motor")
    code: Mapped[str] = mapped_column(String(60), nullable=False)
    # canonical code, e.g. "motor_private", "psv_taxi" - see docs/RATE_CARDS.md
    label: Mapped[str] = mapped_column(String(150))
    # human-readable name as the provider's document calls it, e.g.
    # "Motor Private (070)"

    min_sum_insured: Mapped[Numeric | None] = mapped_column(Numeric(14, 2))
    max_vehicle_age_years: Mapped[int | None] = mapped_column()
    comprehensive_ineligible_action: Mapped[str] = mapped_column(String(20), default="downgrade_to_tpo")
    # downgrade_to_tpo | decline - what happens when a vehicle falls
    # outside min_sum_insured / max_vehicle_age_years above and comprehensive
    # was requested. Only consulted when one of those two limits is set;
    # leaving both NULL (the default) enforces nothing, exactly as before
    # this field existed.

    psv_types: Mapped[list | None] = mapped_column(JSON)
    # Which PSV types this class prices (the quote form's psv_type values, e.g. ["taxi_online"]). NULL = every
    # PSV type that resolves to this class, as before. An insurer whose card covers only online cabs sets this so
    # a yellow-line taxi is not quoted at online-cab rates; the others are then simply not quoted by that insurer.

    source_document: Mapped[str | None] = mapped_column(String(500))
    # e.g. "AMACO Rating Guide - 2026 Revised Motor Rates (circulated 2 Jul 2026)"
    data_confidence: Mapped[str] = mapped_column(String(20), default="verified")
    # verified | needs_review - "needs_review" means the source document
    # didn't extract/parse cleanly; surfaced to staff and in quote metadata
    # rather than silently treated as certain.
    notes: Mapped[str | None] = mapped_column(Text)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class RateCardTier(Base):
    """One priced band within a vehicle class, e.g. "AMACO Motor Private,
    Comprehensive, sum insured 1.0M-2.5M -> 3.5%, min premium 30,000".

    `band_unit` says what `min_value`/`max_value` measure - the same class
    can have sum-insured-banded comprehensive tiers and tonnage- or
    passenger-banded TPO tiers, or no banding at all (a single flat
    amount). `max_value` of NULL means "and above".
    """

    __tablename__ = "rate_card_tiers"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    vehicle_class_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("rate_card_vehicle_classes.id"), nullable=False)

    cover_type: Mapped[str] = mapped_column(String(20))  # comprehensive | tpo
    band_unit: Mapped[str] = mapped_column(String(20), default="sum_insured")
    # sum_insured | tonnes | passengers | subtype | none
    subtype_key: Mapped[str | None] = mapped_column(String(50))
    # used only when band_unit="subtype", e.g. "prime_mover" | "trailer" | "fleet"
    # - lets one class carry several distinct flat TPO options that aren't
    # banded by a number at all (spec: AMACO's general cartage TPO table).

    min_value: Mapped[Numeric | None] = mapped_column(Numeric(14, 2))
    max_value: Mapped[Numeric | None] = mapped_column(Numeric(14, 2))
    # inclusive band [min_value, max_value]; NULL max_value = unbounded above

    rate_percent: Mapped[Numeric | None] = mapped_column(Numeric(6, 3))
    # applied to the sum insured when set
    flat_amount: Mapped[Numeric | None] = mapped_column(Numeric(14, 2))
    # used instead of rate_percent for fixed-amount tiers (most TPO tiers)
    min_premium: Mapped[Numeric | None] = mapped_column(Numeric(14, 2))
    # floor applied after rate_percent * sum_insured is computed

    per_unit_amount: Mapped[Numeric | None] = mapped_column(Numeric(14, 2))
    per_unit_above: Mapped[Numeric | None] = mapped_column(Numeric(14, 2))
    # "25,000 + 500 for every additional tonne": on a tonnage-banded tier, `per_unit_amount` is charged for every
    # tonne the vehicle's `tonnage` is ABOVE `per_unit_above` (rounded up to a whole tonne), on top of the
    # flat/percent amount. Both NULL (the default) adds nothing, exactly as before these columns existed.

    risk_group: Mapped[str | None] = mapped_column(String(40))
    # NULL = applies to every vehicle (the default, and all rows that existed before this column). Otherwise the
    # code of a RateCardVehicleGroup: the row is used only for vehicles of that make/model group, and wins over the
    # NULL rows for the same value band (e.g. Heritage's "high risk models" are rated above KES 1M).
    refer: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # True = the insurer takes this band "on referral": no online price is given, the quote simply isn't offered
    # (e.g. Sanlam Allianz above KES 15M, or Heritage own-goods trucks over 3 tonnes) rather than guessing one.

    label: Mapped[str | None] = mapped_column(String(150))
    # free text describing the band as the source document phrased it,
    # e.g. "1,500,000 - 2,499,999" or "9 - 15 tonnes"
    tier_order: Mapped[int] = mapped_column(default=0)


class RateCardExtension(Base):
    """An optional add-on benefit priced on top of the base premium, e.g.
    PVT, Excess Protector, Courtesy Car, Windscreen, PLL, COMESA Yellow
    Card. `vehicle_class_id` NULL means the extension is a provider-wide
    default available to any of that provider's classes unless a
    class-specific row overrides it.
    """

    __tablename__ = "rate_card_extensions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("insurance_providers.id"), nullable=False)
    vehicle_class_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("rate_card_vehicle_classes.id"))

    code: Mapped[str] = mapped_column(String(50))
    # pvt | excess_protector | courtesy_car | windscreen | pll | comesa_yellow_card | ...
    label: Mapped[str] = mapped_column(String(150))
    basis: Mapped[str] = mapped_column(String(30), default="percent_of_sum_insured")
    # percent_of_sum_insured | flat | per_person
    rate_percent: Mapped[Numeric | None] = mapped_column(Numeric(6, 3))
    flat_amount: Mapped[Numeric | None] = mapped_column(Numeric(14, 2))
    min_amount: Mapped[Numeric | None] = mapped_column(Numeric(14, 2))
    notes: Mapped[str | None] = mapped_column(Text)

    limit_amount: Mapped[Numeric | None] = mapped_column(Numeric(14, 2))
    limit_label: Mapped[str | None] = mapped_column(String(150))
    # Display-only cover limit shown to the customer alongside the price,
    # e.g. "Up to KES 30,000". Never affects the premium calculation.

    min_sum_insured: Mapped[Numeric | None] = mapped_column(Numeric(14, 2))
    max_sum_insured: Mapped[Numeric | None] = mapped_column(Numeric(14, 2))
    # Optional value band this row applies to (both inclusive; NULL = no limit). Several rows may share a code with
    # different bands, e.g. an excess protector charged at 0.5% up to KES 1.5M and 0.25% above it.
    included: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # True = within this band the benefit is INCLUDED in the premium: not offered or priced, listed as included.
    disabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # True (on a class-scoped row) = the insurer does NOT offer this benefit for this class, which suppresses the
    # provider-wide default (e.g. "no excess protector" on motorcycles).


class RateCardFreeBenefit(Base):
    """An included ("free") benefit shown alongside a comprehensive quote -
    windscreen, third party property damage, towing, and so on. Unlike
    RateCardExtension these are never priced; they exist purely so the
    customer sees what comprehensive cover already includes and up to what
    limit, exactly as a broker's own rate card would show it.

    `vehicle_class_id` NULL means "applies to every class for this
    provider", same convention as RateCardExtension.vehicle_class_id.
    A broker with no rows here simply shows no free-benefits section -
    fully optional, nothing to configure unless the broker wants to.
    """

    __tablename__ = "rate_card_free_benefits"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("insurance_providers.id"), nullable=False)
    vehicle_class_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("rate_card_vehicle_classes.id"))

    code: Mapped[str] = mapped_column(String(50))
    label: Mapped[str] = mapped_column(String(150))
    limit_amount: Mapped[Numeric | None] = mapped_column(Numeric(14, 2))
    limit_label: Mapped[str | None] = mapped_column(String(150))
    # Free text as the source rate card phrases it, e.g. "Up to KES
    # 30,000" or "KES 3,000,000 per person, unlimited per event" - kept
    # alongside limit_amount because several of CIC's own limits aren't a
    # single number (per person AND per event, or simply "Applicable").
    top_up_note: Mapped[str | None] = mapped_column(String(255))
    # e.g. "KES 1,000 for every additional KES 10,000 cover"
    cover_type: Mapped[str] = mapped_column(String(20), default="comprehensive")
    # comprehensive | tpo - which cover type this benefit applies to

    min_sum_insured: Mapped[Numeric | None] = mapped_column(Numeric(14, 2))
    max_sum_insured: Mapped[Numeric | None] = mapped_column(Numeric(14, 2))
    # Optional value band (both inclusive; NULL = no limit), for cards whose included benefits change with the
    # vehicle's value - e.g. Sanlam Allianz's Standard Auto up to KES 2.5M versus Premier Auto above it.

    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class RateCardExcess(Base):
    """A claim-time excess (deductible) disclosed at quote time so the
    comparison table can show it, e.g. "Own Damage - 2.5% of sum insured,
    min KES 15,000". Informational for pricing (doesn't change the
    premium) but material to what the customer is actually comparing.
    """

    __tablename__ = "rate_card_excesses"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("insurance_providers.id"), nullable=False)
    vehicle_class_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("rate_card_vehicle_classes.id"), nullable=False)

    peril: Mapped[str] = mapped_column(String(50))
    # own_damage | theft_with_tracking | theft_with_antitheft | theft_without_antitheft
    # | third_party_property_damage | young_inexperienced_driver
    basis: Mapped[str] = mapped_column(String(30), default="percent_of_sum_insured")
    rate_percent: Mapped[Numeric | None] = mapped_column(Numeric(6, 3))
    flat_amount: Mapped[Numeric | None] = mapped_column(Numeric(14, 2))
    min_amount: Mapped[Numeric | None] = mapped_column(Numeric(14, 2))
    label: Mapped[str | None] = mapped_column(String(150))
    min_tonnes: Mapped[Numeric | None] = mapped_column(Numeric(8, 2))
    max_tonnes: Mapped[Numeric | None] = mapped_column(Numeric(8, 2))
    # Optional tonnage band this excess applies to, written the way rate cards word it: the vehicle must be OVER
    # `min_tonnes` and UP TO AND INCLUDING `max_tonnes` (so "up to 20 tonnes" is max 20 and "over 20 tonnes" is min
    # 20 - no gaps, no overlap). When the quote knows the vehicle's tonnage only the matching row is shown; with no
    # tonnage given every row is shown with its own label. Both NULL = applies to every vehicle.

class RateCardVehicleGroup(Base):
    """A named group of makes/models an insurer rates differently - Heritage's "high risk models" (all Subarus,
    Nissans, ... plus named Toyotas), Sanlam Allianz's Probox/Succeed/Sienta/Noah/Voxy group, rare and supercar
    models. A RateCardTier with `risk_group` set to the group's code is used for vehicles in the group.

    Matching is on the quote form's `make` and `model` answers, case-insensitively: `makes` lists makes where every
    model is in the group; `models` lists "make|model" pairs for named models only.
    """

    __tablename__ = "rate_card_vehicle_groups"
    __table_args__ = (UniqueConstraint("provider_id", "code", name="uq_rate_card_group_provider_code"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("insurance_providers.id"), nullable=False)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    label: Mapped[str] = mapped_column(String(150))
    makes: Mapped[list | None] = mapped_column(JSON)
    models: Mapped[list | None] = mapped_column(JSON)
    max_vehicle_age_years: Mapped[int | None] = mapped_column(Integer)
    # A tighter age limit for vehicles in this group than the class's own (Sanlam Allianz: Probox and similar
    # "up to 10 years only"). Enforced together with the class's limit; the stricter of the two applies.
    notes: Mapped[str | None] = mapped_column(Text)

