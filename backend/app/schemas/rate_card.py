import uuid
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, field_validator


class RateCardProviderCreate(BaseModel):
    """Creates a brand-new rate-card-backed broker in one call: the
    InsuranceProvider row plus nothing else - classes/tiers/extensions are
    added afterwards against the returned provider_id. This is the "add a
    new broker" entry point: no code change is needed to bring on a
    broker whose rates you've just been given, only these admin calls.
    """

    name: str
    provider_type: str = "insurer"


class RateCardProviderOut(BaseModel):
    id: uuid.UUID
    name: str
    provider_type: str
    status: str
    integration_mode: str

    model_config = {"from_attributes": True}


class TierIn(BaseModel):
    cover_type: str  # comprehensive | tpo
    band_unit: str = "sum_insured"  # sum_insured | tonnes | passengers | subtype | none
    subtype_key: str | None = None
    min_value: Decimal | None = None
    max_value: Decimal | None = None
    rate_percent: Decimal | None = None
    flat_amount: Decimal | None = None
    min_premium: Decimal | None = None
    per_unit_amount: Decimal | None = None  # charged per tonne above `per_unit_above` (see RateCardTier)
    per_unit_above: Decimal | None = None
    risk_group: str | None = None  # code of a vehicle group (see VehicleGroupIn): the tier applies to that group only
    refer: bool = False  # True = this band is quoted by the insurer on referral: no online price is given
    label: str | None = None
    tier_order: int = 0


class TierOut(TierIn):
    id: uuid.UUID
    vehicle_class_id: uuid.UUID

    model_config = {"from_attributes": True}


class VehicleClassCreate(BaseModel):
    product_category: str = "motor"
    code: str
    label: str
    min_sum_insured: Decimal | None = None
    max_vehicle_age_years: int | None = None
    comprehensive_ineligible_action: str = "downgrade_to_tpo"  # downgrade_to_tpo | decline
    psv_types: list[str] | None = None  # PSV types this class prices (e.g. ["taxi_online"]); None = all
    source_document: str | None = None
    data_confidence: str = "verified"
    notes: str | None = None
    tiers: list[TierIn] = []


class VehicleClassUpdate(BaseModel):
    label: str | None = None
    min_sum_insured: Decimal | None = None
    max_vehicle_age_years: int | None = None
    comprehensive_ineligible_action: str | None = None
    psv_types: list[str] | None = None
    source_document: str | None = None
    data_confidence: str | None = None
    notes: str | None = None
    is_active: bool | None = None


class VehicleClassOut(BaseModel):
    id: uuid.UUID
    provider_id: uuid.UUID
    product_category: str
    code: str
    label: str
    min_sum_insured: Decimal | None
    max_vehicle_age_years: int | None
    comprehensive_ineligible_action: str
    psv_types: list[str] | None = None
    source_document: str | None
    data_confidence: str
    notes: str | None
    is_active: bool

    model_config = {"from_attributes": True}


class VehicleClassDetailOut(VehicleClassOut):
    tiers: list[TierOut] = []
    extensions: list["ExtensionOut"] = []
    excesses: list["ExcessOut"] = []
    free_benefits: list["FreeBenefitOut"] = []
    # Provider-wide rows (no vehicle class): they apply to EVERY class of this provider, and customers
    # see them on every quote. Listed separately so the admin screen shows what customers actually get.
    shared_extensions: list["ExtensionOut"] = []
    shared_free_benefits: list["FreeBenefitOut"] = []


class ExtensionIn(BaseModel):
    """A priced, OPTIONAL extra benefit (courtesy car, loss of keys,
    political violence, excess protector, ...). Every field here is
    optional except code/label/basis - a broker that doesn't offer a
    given extra benefit simply never gets a row for it, which is how
    "optional depending on the broker" is expressed: nothing to disable,
    just nothing created.
    """

    vehicle_class_id: uuid.UUID | None = None  # None = provider-wide default
    code: str
    label: str
    basis: str = "percent_of_sum_insured"  # percent_of_sum_insured | flat | per_person
    rate_percent: Decimal | None = None
    flat_amount: Decimal | None = None
    min_amount: Decimal | None = None
    notes: str | None = None
    limit_amount: Decimal | None = None
    limit_label: str | None = None  # display text, e.g. "Up to KES 30,000"
    # Optional value band this row applies to (both inclusive) - several rows may share a code with different
    # bands - and what the benefit is within it: `included` = part of the premium (not offered or priced),
    # `disabled` (class-scoped) = the insurer does not offer it for this class.
    min_sum_insured: Decimal | None = None
    max_sum_insured: Decimal | None = None
    included: bool = False
    disabled: bool = False


class ExtensionOut(ExtensionIn):
    id: uuid.UUID
    provider_id: uuid.UUID

    model_config = {"from_attributes": True}


class FreeBenefitIn(BaseModel):
    """An included ("free") benefit shown alongside a comprehensive quote -
    windscreen, third party property damage, towing, and so on. Never
    priced. All limit fields are optional so a broker can record just a
    label with no numeric limit (e.g. "Riot and strike - Applicable").
    """

    vehicle_class_id: uuid.UUID | None = None  # None = provider-wide default
    code: str
    label: str
    limit_amount: Decimal | None = None
    limit_label: str | None = None
    top_up_note: str | None = None
    cover_type: str = "comprehensive"  # comprehensive | tpo
    min_sum_insured: Decimal | None = None  # optional value band (both inclusive), e.g. Standard vs Premier cover
    max_sum_insured: Decimal | None = None


class FreeBenefitOut(FreeBenefitIn):
    id: uuid.UUID
    provider_id: uuid.UUID
    is_active: bool = True

    model_config = {"from_attributes": True}


class PaymentPlanIn(BaseModel):
    """One broker-configurable payment plan. See
    app/services/motor_terms.py for how a plan turns into a concrete
    payment schedule; every numeric field here is a rate-card-style input
    an admin can change without a deploy if a broker's terms change.
    """

    code: str
    label: str
    type: str = "full"  # full | installments
    enabled: bool = True
    applies_to: list[str] = ["comprehensive", "tpo"]  # which cover types this plan is offered for
    deposit_percent: Decimal | None = None  # e.g. 30 for a 30% deposit; 0/None = no deposit
    installment_options: list[int] = []  # e.g. [3, 4] - number of instalments a customer can choose between
    sticker_months_per_payment: int | None = None
    # set (e.g. 1) when each payment in this plan buys that many months of
    # sticker cover rather than the whole term up front


class PaymentPlansUpdate(BaseModel):
    plans: list[PaymentPlanIn]


class QuoteScope(BaseModel):
    """When an insurer opens for a motor quote request: which cover types, for each kind of vehicle.

    `open_for` null = open for everything (no restriction). Otherwise the insurer is asked for a price only when the
    request's vehicle group maps to a list containing the request's cover type. See app/services/provider_scope.py.
    """

    open_for: dict[Literal["private", "commercial", "psv", "specialised"], list[Literal["comprehensive", "tpo"]]] | None = None

    @field_validator("open_for")
    @classmethod
    def _tidy(cls, table):
        if table is None:
            return None
        tidy = {group: [c for c in ("comprehensive", "tpo") if c in covers] for group, covers in table.items()}
        tidy = {group: covers for group, covers in tidy.items() if covers}
        if not tidy:
            raise ValueError(
                "Choose at least one case for this insurer to open for. To stop showing an insurer altogether, "
                "set it inactive instead."
            )
        return tidy


class ExcessIn(BaseModel):
    vehicle_class_id: uuid.UUID
    peril: str
    basis: str = "percent_of_sum_insured"
    rate_percent: Decimal | None = None
    flat_amount: Decimal | None = None
    min_amount: Decimal | None = None
    label: str | None = None
    min_tonnes: Decimal | None = None  # optional tonnage band this excess applies to (see RateCardExcess)
    max_tonnes: Decimal | None = None


class ExcessOut(ExcessIn):
    id: uuid.UUID
    provider_id: uuid.UUID

    model_config = {"from_attributes": True}


class RateCardQuotePreviewRequest(BaseModel):
    """Lets an admin sanity-check a class/tier edit immediately, without
    running a full customer quote request end to end."""

    answers: dict


VehicleClassDetailOut.model_rebuild()

class VehicleGroupIn(BaseModel):
    """A set of makes/models an insurer rates differently (e.g. Heritage's "high risk models"). A tier whose
    `risk_group` is this group's code applies to vehicles in the group. Matching is case-insensitive on the quote
    form's make and model: `makes` lists makes where every model counts, `models` lists "make|model" pairs."""

    code: str
    label: str
    makes: list[str] = []
    models: list[str] = []
    max_vehicle_age_years: int | None = None
    notes: str | None = None


class VehicleGroupOut(VehicleGroupIn):
    id: uuid.UUID
    provider_id: uuid.UUID

    model_config = {"from_attributes": True}

