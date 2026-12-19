"""Third Party Only is one standard price (premium + levies + stamp duty), no add-ons, one standard excess amount,
paid a month at a time with a one-month sticker each payment - and CIC's two rate cards (effective 1 July 2026) are
loaded exactly as published.

The pricing tests call the engine directly with the test session, so they price against exactly what the seed
loaded. Needs the same real Postgres as the rest of the suite.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.services import motor_terms
from app.services.rate_card_engine import compute_motor_premium

STAMP, PHCF, ITL = Decimal("40"), Decimal("0.0025"), Decimal("0.002")


async def _cic(db_session):
    from app.db.seed import seed_rate_cards
    from app.models.provider import InsuranceProvider

    await seed_rate_cards(db_session)
    await db_session.commit()
    return str((await db_session.scalar(select(InsuranceProvider).where(InsuranceProvider.name == "CIC General Insurance Ltd"))).id)


def _total(premium: str) -> Decimal:
    p = Decimal(premium)
    return p + (p * PHCF).quantize(Decimal("0.01")) + (p * ITL).quantize(Decimal("0.01")) + STAMP


# ------------------------------------------------------------------ TPO: one standard price


async def test_a_private_tpo_quote_is_the_standard_premium_plus_levies_and_stamp_duty_only(db_session):
    cic = await _cic(db_session)
    q = await compute_motor_premium(db_session, cic, {"value": 900000, "usage": "private", "cover_type": "third_party"})

    assert q.cover_type == "tpo" and q.base_premium == Decimal("7500")  # CIC: Third Party single unit Kshs 7,500
    assert q.extensions_total == 0 and q.extensions == []
    assert q.total == _total("7500") == Decimal("7573.75")  # 7,500 + 18.75 + 15.00 + 40


async def test_a_tpo_quote_offers_nothing_to_tick_not_add_ons_and_not_excess_protectors(db_session):
    cic = await _cic(db_session)
    q = await compute_motor_premium(db_session, cic, {"value": 900000, "usage": "private", "cover_type": "third_party"})
    assert q.optional_extensions == []

    comprehensive = await compute_motor_premium(db_session, cic, {"value": 900000, "usage": "private", "cover_type": "comprehensive"})
    kinds = {o["kind"] for o in comprehensive.optional_extensions}
    assert "excess_protector" in kinds and len(comprehensive.optional_extensions) > 3  # unchanged for comprehensive


async def test_extras_asked_for_on_tpo_are_refused_not_priced_in(db_session):
    cic = await _cic(db_session)
    answers = {"value": 900000, "usage": "private", "cover_type": "third_party", "extensions": ["courtesy_car", "excess_protector_own_damage"]}
    q = await compute_motor_premium(db_session, cic, answers)
    assert q.extensions_total == 0 and q.total == Decimal("7573.75")
    assert any("not available on Third Party Only" in a for a in q.assumptions)


async def test_a_comprehensive_request_downgraded_to_tpo_is_priced_exactly_like_tpo(db_session):
    """CIC: a vehicle worth under Kshs 500,000 is insured Third Party Only."""
    cic = await _cic(db_session)
    q = await compute_motor_premium(
        db_session, cic, {"value": 300000, "usage": "private", "cover_type": "comprehensive", "extensions": ["courtesy_car"]}
    )
    assert q.cover_type == "tpo" and q.optional_extensions == [] and q.extensions_total == 0
    assert [p["plan_code"] for p in q.payment_plans] == ["tpo_monthly"]


# ------------------------------------------------------------------ TPO: one standard excess


async def test_tpo_shows_only_the_standard_third_party_excess_never_the_others(db_session):
    cic = await _cic(db_session)
    q = await compute_motor_premium(db_session, cic, {"value": 900000, "usage": "private", "cover_type": "third_party"})
    assert {e["peril"] for e in q.excesses} == {"third_party_property_damage", "third_party_bodily_injury"}
    assert q.excesses[0]["label"] == "Third Party Property Damage - Kshs. 7,500"  # property damage first
    assert all(e.get("standard") for e in q.excesses)  # flagged fixed: nothing to tick or untick

    comprehensive = await compute_motor_premium(db_session, cic, {"value": 900000, "usage": "private", "cover_type": "comprehensive"})
    assert {"own_damage", "young_driver_under_21", "novice_driver", "theft_without_antitheft"} <= {e["peril"] for e in comprehensive.excesses}
    assert not any(e.get("standard") for e in comprehensive.excesses)


@pytest.mark.parametrize(
    "vehicle_class, expected",
    [
        ("motor_private", "Kshs. 7,500"),
        ("motor_commercial_own_goods", "Kshs. 10,000"),
    ],
)
async def test_the_standard_tpo_excess_follows_the_insurer_and_the_type_of_vehicle(db_session, vehicle_class, expected):
    cic = await _cic(db_session)
    q = await compute_motor_premium(db_session, cic, {"vehicle_class": vehicle_class, "value": 900000, "cover_type": "third_party", "tonnage": 2})
    assert expected in q.excesses[0]["label"]


@pytest.mark.parametrize("tonnes, amount", [(5, "20,000"), (20, "20,000"), (20.5, "30,000"), (35, "30,000")])
async def test_general_cartage_excess_follows_the_vehicles_size(db_session, tonnes, amount):
    cic = await _cic(db_session)
    q = await compute_motor_premium(
        db_session, cic, {"vehicle_class": "motor_commercial_general_cartage", "cover_type": "third_party", "tonnage": tonnes, "value": 2000000}
    )
    property_damage = [e for e in q.excesses if e["peril"] == "third_party_property_damage"]
    assert len(property_damage) == 1 and f"Kshs. {amount}" in property_damage[0]["label"]


async def test_cartage_with_no_tonnage_given_shows_both_bands_each_labelled(db_session):
    cic = await _cic(db_session)
    q = await compute_motor_premium(
        db_session, cic, {"vehicle_class": "motor_commercial_general_cartage", "cover_type": "third_party", "value": 2000000}
    )
    labels = [e["label"] for e in q.excesses if e["peril"] == "third_party_property_damage"]
    assert len(labels) == 2 and any("up to 20 tonnes" in l for l in labels) and any("over 20 tonnes" in l for l in labels)


async def test_prime_mover_carries_the_general_cartage_excess_schedule(db_session):
    cic = await _cic(db_session)
    q = await compute_motor_premium(
        db_session, cic, {"vehicle_class": "motor_commercial_prime_mover", "cover_type": "comprehensive", "value": 6000000, "tonnage": 40}
    )
    perils = {e["peril"] for e in q.excesses}
    assert {"third_party_property_damage", "own_damage", "theft_with_antitheft", "young_driver_under_21"} <= perils
    assert [e["label"] for e in q.excesses if e["peril"] == "third_party_property_damage"] == [
        "Third Party Property Damage, over 20 tonnes - Kshs. 30,000"
    ]


# ------------------------------------------------------------------ TPO: a month at a time


async def test_tpo_is_paid_monthly_with_a_one_month_sticker_each_payment_never_annually(db_session):
    cic = await _cic(db_session)
    q = await compute_motor_premium(db_session, cic, {"value": 900000, "usage": "private", "cover_type": "third_party"})

    assert [p["plan_code"] for p in q.payment_plans] == ["tpo_monthly"]  # no pay-in-full for the year
    plan = q.payment_plans[0]
    assert plan["installments"] == 12 and plan["sticker_months_per_payment"] == 1
    # The WHOLE quoted TPO amount (premium + levies + stamp duty) is paid each month - nothing is divided by twelve
    amounts = [Decimal(leg["amount"]) for leg in plan["schedule"]]
    assert Decimal(plan["due_now"]) == q.total == Decimal("7573.75")
    assert amounts == [q.total] * 12
    first, second = plan["schedule"][0], plan["schedule"][1]
    assert first["cover_from"] == date.today().isoformat()
    assert date.fromisoformat(first["cover_to"]) == motor_terms.add_months(date.today(), 1) - timedelta(days=1)
    assert date.fromisoformat(second["cover_from"]) == motor_terms.add_months(date.today(), 1)  # each month's sticker follows the last


async def test_tpo_is_always_the_full_amount_a_month_whatever_plans_a_broker_has_configured():
    plans = [
        {"code": "full", "label": "Pay in full", "type": "full", "enabled": True, "applies_to": ["comprehensive", "tpo"]},
        {"code": "monthly", "label": "Our monthly", "type": "installments", "enabled": True, "applies_to": ["comprehensive", "tpo"],
         "deposit_percent": "0", "installment_options": [6, 12], "sticker_months_per_payment": 1},
        {"code": "deposit_30", "label": "30% deposit", "type": "installments", "enabled": True, "applies_to": ["tpo"],
         "deposit_percent": "30", "installment_options": [3]},  # no sticker per payment: not a TPO plan
    ]
    # a broker's pay-in-full, monthly-split and deposit plans never apply to TPO: the answer is the same every time
    for configured in (plans, [plans[0]], [plans[1]], None):
        options = motor_terms.build_tpo_options(configured, Decimal("7573.75"))
        assert [(o["plan_code"], o["installments"], o["type"]) for o in options] == [("tpo_monthly", 12, "installments")]
        assert options[0]["due_now"] == "7573.75" and {leg["amount"] for leg in options[0]["schedule"]} == {"7573.75"}


async def test_comprehensive_payment_options_are_untouched(db_session):
    cic = await _cic(db_session)
    q = await compute_motor_premium(db_session, cic, {"value": 900000, "usage": "private", "cover_type": "comprehensive"})
    assert "tpo_monthly" not in {p["plan_code"] for p in q.payment_plans}


# ------------------------------------------------------------------ CIC rate card, as published


@pytest.mark.parametrize(
    "value, rate",
    [(900000, "6"), (1000000, "6"), (1200000, "5"), (2000000, "4"), (4000000, "3.5"), (8000000, "3")],
)
async def test_cic_private_comprehensive_bands(db_session, value, rate):
    cic = await _cic(db_session)
    q = await compute_motor_premium(db_session, cic, {"value": value, "usage": "private", "cover_type": "comprehensive"})
    expected = max(Decimal(value) * Decimal(rate) / 100, Decimal("37500"))  # the card's minimum premium
    assert q.base_premium == expected.quantize(Decimal("0.01"))


async def test_cic_private_cars_can_buy_political_violence_as_the_card_lists(db_session):
    cic = await _cic(db_session)
    q = await compute_motor_premium(db_session, cic, {"value": 2000000, "usage": "private", "cover_type": "comprehensive", "extensions": ["political_violence"]})
    pvt = next(e for e in q.extensions if e["code"] == "political_violence")
    assert Decimal(pvt["amount"]) == Decimal("5000")  # 0.25% of 2,000,000, above the Kshs 2,500 minimum
    small = await compute_motor_premium(db_session, cic, {"value": 600000, "usage": "private", "cover_type": "comprehensive", "extensions": ["political_violence"]})
    assert Decimal(next(e for e in small.extensions if e["code"] == "political_violence")["amount"]) == Decimal("2500")


@pytest.mark.parametrize(
    "tonnes, premium",
    [
        (2, "15000"), (5, "17000"), (15, "20000"), (25, "25000"),
        (30, "25000"),     # exactly 30 tonnes is still "20 - 30 tons"
        (30.2, "25500"),   # a started extra tonne counts
        (31, "25500"), (40, "30000"), (45.5, "33000"),
    ],
)
async def test_cic_general_cartage_third_party_rates_including_the_per_tonne_addition_over_30(db_session, tonnes, premium):
    cic = await _cic(db_session)
    q = await compute_motor_premium(
        db_session, cic, {"vehicle_class": "motor_commercial_general_cartage", "cover_type": "third_party", "tonnage": tonnes, "value": 3000000}
    )
    assert q.base_premium == Decimal(premium)  # over 30: Kshs 25,000 + Kshs 500 for every additional tonne
    assert q.total == _total(premium)


async def test_cic_own_goods_and_institutional_rates(db_session):
    cic = await _cic(db_session)
    own_goods = await compute_motor_premium(
        db_session, cic, {"vehicle_class": "motor_commercial_own_goods", "cover_type": "comprehensive", "value": 2000000, "tonnage": 5}
    )
    assert own_goods.base_premium == Decimal("100000.00")  # 5% (single unit)
    own_goods_small = await compute_motor_premium(
        db_session, cic, {"vehicle_class": "motor_commercial_own_goods", "cover_type": "comprehensive", "value": 600000, "tonnage": 5}
    )
    assert own_goods_small.base_premium == Decimal("50000.00")  # 5% = 30,000, lifted to the Kshs 50,000 minimum

    # The card gives institutional vehicles 4% and NO minimum premium: it is no longer floored at an unsourced 50,000.
    institutional = await compute_motor_premium(
        db_session, cic, {"vehicle_class": "motor_commercial_institutional", "cover_type": "comprehensive", "value": 600000}
    )
    assert institutional.base_premium == Decimal("24000.00")


# ------------------------------------------------------------------ CIC fleet and the other commercial classes


async def test_cic_prices_private_fleet_business_as_the_card_says(db_session):
    cic = await _cic(db_session)
    single = await compute_motor_premium(db_session, cic, {"vehicle_class": "motor_private", "value": 2000000, "cover_type": "third_party"})
    fleet = await compute_motor_premium(db_session, cic, {"vehicle_class": "motor_private_fleet_individual", "value": 2000000, "cover_type": "third_party"})
    assert single.base_premium == Decimal("7500") and fleet.base_premium == Decimal("6500")  # fleet Third Party: 6,500

    # comprehensive is the same value bands for a single unit and a fleet
    one = await compute_motor_premium(db_session, cic, {"vehicle_class": "motor_private", "value": 2000000, "cover_type": "comprehensive"})
    many = await compute_motor_premium(db_session, cic, {"vehicle_class": "motor_private_fleet_individual", "value": 2000000, "cover_type": "comprehensive"})
    assert one.base_premium == many.base_premium == Decimal("80000.00")  # 4% of 2,000,000

    corporate = await compute_motor_premium(db_session, cic, {"vehicle_class": "motor_private_corporate", "value": 2000000, "cover_type": "comprehensive"})
    corporate_fleet = await compute_motor_premium(db_session, cic, {"vehicle_class": "motor_private_fleet_corporate", "value": 2000000, "cover_type": "comprehensive"})
    assert corporate.base_premium == corporate_fleet.base_premium == Decimal("80000.00")  # 4%, fleet and non-fleet alike
    tp = await compute_motor_premium(db_session, cic, {"vehicle_class": "motor_private_fleet_corporate", "value": 2000000, "cover_type": "third_party"})
    assert tp.base_premium == Decimal("6500")


async def test_cic_fleet_tpo_follows_the_same_tpo_rules(db_session):
    cic = await _cic(db_session)
    q = await compute_motor_premium(db_session, cic, {"vehicle_class": "motor_private_fleet_individual", "value": 2000000, "cover_type": "third_party"})
    assert q.optional_extensions == [] and q.total == _total("6500")
    assert [p["plan_code"] for p in q.payment_plans] == ["tpo_monthly"]
    assert q.excesses[0]["label"] == "Third Party Property Damage - Kshs. 7,500"


async def test_cic_prime_mover_and_institutional_quote(db_session):
    cic = await _cic(db_session)
    prime = await compute_motor_premium(
        db_session, cic, {"vehicle_class": "motor_commercial_prime_mover", "value": 6000000, "cover_type": "third_party", "tonnage": 40}
    )
    assert prime.base_premium == Decimal("20000")  # prime mover Third Party, per the card
    institutional = await compute_motor_premium(
        db_session, cic, {"vehicle_class": "motor_commercial_institutional", "value": 2000000, "cover_type": "third_party"}
    )
    assert institutional.base_premium == Decimal("7500")  # institutional Third Party only, per the card
