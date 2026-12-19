"""Heritage, Sanlam Allianz and Pioneer's updated rating card, priced through the real engine against figures worked
out by hand from the published cards (the arithmetic is in each case's comment).

Calls the engine directly with the test session, so every price comes from exactly what the seed loaded.
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.services.rate_card_engine import RateCardIneligible, RateCardNotConfigured, compute_motor_premium

THIS_YEAR = date.today().year
RECENT = THIS_YEAR - 2


async def _provider(db_session, name_prefix):
    from app.db.seed import seed_rate_cards
    from app.models.provider import InsuranceProvider

    await seed_rate_cards(db_session)
    await db_session.commit()
    return str((await db_session.scalar(select(InsuranceProvider).where(InsuranceProvider.name.like(f"{name_prefix}%")))).id)


def _answers(**kw):
    return {"cover_type": "comprehensive", "year": RECENT, "make": "Toyota", "model": "Vitz", **kw}


def _optional(q):
    return {o["code"]: Decimal(o["amount"]) for o in q.optional_extensions}


def _free_labels(q):
    return [f["label"] for f in q.free_benefits]


# ============================================================================================ HERITAGE


@pytest.mark.parametrize(
    "value, premium",
    [
        (600000, "50000.00"),    # 7% = 42,000, lifted to the 50,000 minimum
        (800000, "56000.00"),    # 7% = 56,000
        (1000000, "70000.00"),   # exactly KES 1M is still "up to KES 1M": 7% = 70,000
        (1200000, "70000.00"),   # other models 4.75% = 57,000, lifted to the 70,000 minimum
        (1500000, "71250.00"),   # 4.75% = 71,250
        (2000000, "71250.00"),   # 3.5% = 70,000, lifted to 71,250
        (3000000, "90000.00"),   # 3% = 90,000 (above the 87,500 minimum)
    ],
)
async def test_heritage_private_other_models(db_session, value, premium):
    heritage = await _provider(db_session, "Heritage")
    q = await compute_motor_premium(db_session, heritage, _answers(value=value))
    assert q.base_premium == Decimal(premium)


@pytest.mark.parametrize(
    "make, model, value, premium",
    [
        ("Subaru", "Forester", 1200000, "70000.00"),   # all Subarus are high risk: 5% = 60,000 -> min 70,000
        ("Subaru", "Forester", 1500000, "75000.00"),   # 5% = 75,000
        ("SUBARU", "Impreza", 2000000, "80000.00"),    # make match is case-insensitive: 4% = 80,000 (min 75,000)
        ("Nissan", "Note", 3000000, "90000.00"),       # 3% = 90,000
        ("Toyota", "Noah", 2000000, "80000.00"),       # a named Toyota: 4% = 80,000
        ("Toyota", "Corolla Axio", 1200000, "70000.00"),  # model names are matched by their first word
        ("Toyota", "Vitz", 2000000, "71250.00"),       # NOT high risk: 3.5% = 70,000 -> min 71,250
        ("Subaru", "Forester", 800000, "56000.00"),    # up to KES 1M every model is 7%, high risk or not
    ],
)
async def test_heritage_private_high_risk_models(db_session, make, model, value, premium):
    heritage = await _provider(db_session, "Heritage")
    q = await compute_motor_premium(db_session, heritage, _answers(make=make, model=model, value=value))
    assert q.base_premium == Decimal(premium)


async def test_heritage_rare_models_are_rated_from_kes_500000(db_session):
    heritage = await _provider(db_session, "Heritage")
    small = await compute_motor_premium(db_session, heritage, _answers(make="Porsche", model="Macan", value=700000))
    assert small.base_premium == Decimal("50000.00")  # 3.5% = 24,500 -> min 50,000 (a normal car would pay 7%)
    big = await compute_motor_premium(db_session, heritage, _answers(make="Porsche", model="Cayenne", value=3000000))
    assert big.base_premium == Decimal("105000.00")  # 3.5%


async def test_heritage_private_extras_follow_the_value_band(db_session):
    heritage = await _provider(db_session, "Heritage")
    low = _optional(await compute_motor_premium(db_session, heritage, _answers(value=800000)))
    assert low == {"excess_protector": Decimal("5000.00"), "pvt": Decimal("2500.00"), "loss_of_use": Decimal("3000.00")}
    # 0.5% of 800,000 = 4,000 -> min 5,000; 0.25% = 2,000 -> min 2,500; loss of use is KES 3,000 a unit
    mid = _optional(await compute_motor_premium(db_session, heritage, _answers(value=1200000)))
    assert mid["excess_protector"] == Decimal("6000.00") and mid["pvt"] == Decimal("3000.00")  # 0.5% / 0.25% of 1.2M
    high = _optional(await compute_motor_premium(db_session, heritage, _answers(value=2000000)))
    assert high["excess_protector"] == Decimal("6000.00")  # above KES 1.5M: 0.25% = 5,000 -> min 6,000
    assert high["pvt"] == Decimal("5000.00")


async def test_heritage_third_party_only_and_eligibility(db_session):
    heritage = await _provider(db_session, "Heritage")
    tpo = await compute_motor_premium(db_session, heritage, _answers(cover_type="third_party", value=900000))
    assert tpo.cover_type == "tpo" and tpo.base_premium == Decimal("10000") and tpo.total == Decimal("10085.00")  # 10,000 + 25 + 20 + 40
    assert tpo.optional_extensions == []  # TPO rules: nothing to tick
    cheap = await compute_motor_premium(db_session, heritage, _answers(value=400000))
    assert cheap.cover_type == "tpo" and cheap.base_premium == Decimal("10000")  # below the KES 500,000 minimum
    old = await compute_motor_premium(db_session, heritage, _answers(value=900000, year=THIS_YEAR - 16))
    assert old.cover_type == "tpo"  # over the 15-year limit


async def test_heritage_corporate_clients_are_referred_but_can_buy_third_party_only(db_session):
    heritage = await _provider(db_session, "Heritage")
    with pytest.raises(RateCardNotConfigured, match="referral"):
        await compute_motor_premium(db_session, heritage, _answers(vehicle_class="motor_private_corporate", value=2000000))
    tpo = await compute_motor_premium(
        db_session, heritage, _answers(vehicle_class="motor_private_corporate", cover_type="third_party", value=2000000)
    )
    assert tpo.base_premium == Decimal("10000")


@pytest.mark.parametrize(
    "vehicle_class, tonnes, premium",
    [
        ("motor_commercial_general_cartage", 5, "20000"), ("motor_commercial_general_cartage", 8, "20000"),
        ("motor_commercial_general_cartage", 15, "25000"), ("motor_commercial_general_cartage", 25, "30000"),
        ("motor_commercial_own_goods", 2, "12000"), ("motor_commercial_own_goods", 5, "15000"),
        ("motor_commercial_own_goods", 10, "22500"), ("motor_commercial_prime_mover", 40, "25000"),
    ],
)
async def test_heritage_commercial_third_party_only(db_session, vehicle_class, tonnes, premium):
    heritage = await _provider(db_session, "Heritage")
    q = await compute_motor_premium(
        db_session, heritage, _answers(vehicle_class=vehicle_class, cover_type="third_party", tonnage=tonnes, value=3000000)
    )
    assert q.base_premium == Decimal(premium) and q.optional_extensions == []


async def test_heritage_commercial_comprehensive(db_session):
    heritage = await _provider(db_session, "Heritage")
    cartage = await compute_motor_premium(
        db_session, heritage, _answers(vehicle_class="motor_commercial_general_cartage", value=3000000, tonnage=10)
    )
    assert cartage.base_premium == Decimal("144000.00")  # 4.8% (non-fleet)
    assert _optional(cartage) == {"excess_protector": Decimal("15000.00"), "pvt": Decimal("9000.00")}  # 0.5% min 12,500; 0.3% min 3,000
    own = await compute_motor_premium(db_session, heritage, _answers(vehicle_class="motor_commercial_own_goods", value=1500000, tonnage=2))
    assert own.base_premium == Decimal("60000.00")  # 4.0%
    assert _optional(own)["excess_protector"] == Decimal("10000.00")  # 0.5% = 7,500 -> min 10,000 (pick-ups and small lorries)
    institutional = await compute_motor_premium(db_session, heritage, _answers(vehicle_class="motor_commercial_institutional", value=2000000))
    assert institutional.base_premium == Decimal("70000.00")  # 3.5%


@pytest.mark.parametrize(
    "answers",
    [
        {"vehicle_class": "motor_commercial_own_goods", "tonnage": 5, "value": 1500000},          # no own-goods rate above 3 tons
        {"vehicle_class": "motor_commercial_prime_mover", "tonnage": 40, "value": 5000000},       # no prime mover comprehensive rate
        {"vehicle_class": "motor_commercial_general_cartage", "tonnage": 35, "cover_type": "third_party", "value": 5000000},  # no TPO over 30 t
    ],
)
async def test_heritage_prices_the_card_does_not_state_are_referred_not_guessed(db_session, answers):
    heritage = await _provider(db_session, "Heritage")
    with pytest.raises(RateCardNotConfigured, match="referral"):
        await compute_motor_premium(db_session, heritage, _answers(**answers))


# ============================================================================================ SANLAM ALLIANZ


@pytest.mark.parametrize(
    "value, premium",
    [
        (600000, "50000.00"),     # 6% = 36,000 -> min 50,000
        (800000, "50000.00"),     # 6% = 48,000 -> min 50,000
        (1000000, "60000.00"),    # exactly 1M is the first band: 6%
        (1200000, "60000.00"),    # 5% = 60,000
        (1500000, "75000.00"),    # exactly 1.5M is still 5%
        (2000000, "80000.00"),    # 4% = 80,000
        (2500000, "100000.00"),   # exactly 2.5M is still Standard Auto: 4%
        (2500001, "75000.03"),    # Premier Auto from KES 2,500,001: 3% (the card's own step down)
        (3000000, "90000.00"),
        (15000000, "450000.00"),  # 3% of 15M
    ],
)
async def test_sanlam_private_standard_and_premier_rates(db_session, value, premium):
    sanlam = await _provider(db_session, "Sanlam")
    q = await compute_motor_premium(db_session, sanlam, _answers(value=value))
    assert q.base_premium == Decimal(premium)


@pytest.mark.parametrize("value, premium", [(800000, "60000.00"), (1200000, "87000.00"), (2000000, "140000.00"), (3000000, "90000.00")])
@pytest.mark.parametrize("model", ["Probox", "Succeed", "Sienta", "Noah", "Voxy"])
async def test_sanlam_probox_group_pays_the_higher_rates_until_premier(db_session, model, value, premium):
    sanlam = await _provider(db_session, "Sanlam")
    q = await compute_motor_premium(db_session, sanlam, _answers(model=model, value=value))
    assert q.base_premium == Decimal(premium)  # 7.5% / 7.25% / 7%; above KES 2.5M the Premier 3% applies to all


async def test_sanlam_probox_group_is_only_insured_up_to_10_years(db_session):
    sanlam = await _provider(db_session, "Sanlam")
    with pytest.raises(RateCardIneligible, match="10 years"):
        await compute_motor_premium(db_session, sanlam, _answers(model="Probox", value=800000, year=THIS_YEAR - 12))
    ok = await compute_motor_premium(db_session, sanlam, _answers(model="Vitz", value=800000, year=THIS_YEAR - 12))
    assert ok.base_premium == Decimal("50000.00")  # other makes go to 15 years


@pytest.mark.parametrize("make", ["Ferrari", "Lamborghini", "Maserati", "Dodge", "Cadillac", "Acura", "ferrari"])
async def test_sanlam_rare_models_are_referred_not_priced(db_session, make):
    sanlam = await _provider(db_session, "Sanlam")
    with pytest.raises(RateCardNotConfigured, match="referral"):
        await compute_motor_premium(db_session, sanlam, _answers(make=make, model="Any", value=9000000))


async def test_sanlam_above_15_million_is_referred(db_session):
    sanlam = await _provider(db_session, "Sanlam")
    with pytest.raises(RateCardNotConfigured, match="referral"):
        await compute_motor_premium(db_session, sanlam, _answers(value=16000000))


async def test_sanlam_does_not_sell_third_party_only_online_and_declines_ineligible_vehicles(db_session):
    sanlam = await _provider(db_session, "Sanlam")
    with pytest.raises(RateCardNotConfigured, match="no tpo rates"):
        await compute_motor_premium(db_session, sanlam, _answers(cover_type="third_party", value=900000))
    with pytest.raises(RateCardIneligible):  # below the KES 500,000 minimum: declined, not downgraded to a TPO it doesn't sell
        await compute_motor_premium(db_session, sanlam, _answers(value=400000))
    with pytest.raises(RateCardIneligible):
        await compute_motor_premium(db_session, sanlam, _answers(value=900000, year=THIS_YEAR - 16))


async def test_sanlam_excess_protector_is_included_above_1_5_million(db_session):
    sanlam = await _provider(db_session, "Sanlam")
    low = await compute_motor_premium(db_session, sanlam, _answers(value=1000000))
    assert _optional(low)["excess_protector"] == Decimal("5000.00")  # 0.25% = 2,500 -> min 5,000
    edge = await compute_motor_premium(db_session, sanlam, _answers(value=1500000))
    assert _optional(edge)["excess_protector"] == Decimal("5000.00")  # exactly 1.5M is still charged: 0.25% = 3,750 -> 5,000
    high = await compute_motor_premium(db_session, sanlam, _answers(value=2000000))
    assert "excess_protector" not in _optional(high)
    assert any("excess protector (included)" in label for label in _free_labels(high))


async def test_sanlam_included_extras_are_never_charged_even_if_requested(db_session):
    sanlam = await _provider(db_session, "Sanlam")
    plain = await compute_motor_premium(db_session, sanlam, _answers(value=2000000))
    asked = await compute_motor_premium(db_session, sanlam, _answers(value=2000000, extensions=["excess_protector"]))
    assert asked.extensions_total == 0 and asked.total == plain.total
    assert not any("not configured" in a for a in asked.assumptions)  # silently included, not "skipped"
    charged = await compute_motor_premium(db_session, sanlam, _answers(value=800000, extensions=["excess_protector"]))
    assert charged.extensions_total == Decimal("5000.00")


async def test_sanlam_other_extras_and_loss_of_use_by_product(db_session):
    sanlam = await _provider(db_session, "Sanlam")
    standard = _optional(await compute_motor_premium(db_session, sanlam, _answers(value=2000000)))
    assert standard["pvt"] == Decimal("5000.00")           # 0.25% of 2M
    assert standard["loss_of_use"] == Decimal("13500.00")  # 15% of (3,000 x 30 days)
    premier = _optional(await compute_motor_premium(db_session, sanlam, _answers(value=3000000)))
    assert premier["pvt"] == Decimal("7500.00")            # 0.25% of 3M, no minimum
    assert premier["loss_of_use"] == Decimal("22500.00")   # 15% of (5,000 x 30 days)
    small = _optional(await compute_motor_premium(db_session, sanlam, _answers(value=800000)))
    assert small["pvt"] == Decimal("3000.00")              # 0.25% = 2,000 -> min 3,000


async def test_sanlam_standard_and_premier_include_different_benefits(db_session):
    sanlam = await _provider(db_session, "Sanlam")
    standard = await compute_motor_premium(db_session, sanlam, _answers(value=2000000))
    premier = await compute_motor_premium(db_session, sanlam, _answers(value=3000000))
    limits = lambda q: {f["code"]: f["limit_label"] for f in q.free_benefits}
    assert limits(standard)["windscreen"] == "Up to KES 50,000" and limits(premier)["windscreen"] == "Up to KES 100,000"
    assert limits(standard)["third_party_property_damage"] == "Up to KES 5,000,000"
    assert limits(premier)["third_party_property_damage"] == "Up to KES 30,000,000"
    assert "enhanced_personal_accident" in limits(premier) and "enhanced_personal_accident" not in limits(standard)
    assert len([f for f in standard.free_benefits if f["code"] == "windscreen"]) == 1  # one row per benefit, never both bands
    assert {e["peril"] for e in standard.excesses} >= {"own_damage", "theft_without_antitheft", "third_party_property_damage"}


@pytest.mark.parametrize(
    "vehicle_class, value, premium",
    [
        ("motor_commercial_own_goods", 800000, "50000.00"),       # 4.5% = 36,000 -> min 50,000
        ("motor_commercial_own_goods", 1500000, "67500.00"),      # 4.5%
        ("motor_commercial_general_cartage", 2000000, "100000.00"),  # 4.5% = 90,000 -> min 100,000
        ("motor_commercial_general_cartage", 3000000, "135000.00"),
        ("driving_school", 1000000, "55000.00"),                  # 5.5%
        ("institution_corporate_bus", 2000000, "70000.00"),       # 3.5%
        ("school_bus", 2000000, "70000.00"),
        ("tractor_special_type", 500000, "30000.00"),             # 3.5% = 17,500 -> min 30,000
        ("tractor_special_type", 2000000, "70000.00"),
        ("ambulance_fire", 600000, "50000.00"),                   # 6% = 36,000 -> min 50,000
        ("ambulance_fire", 2000000, "120000.00"),
    ],
)
async def test_sanlam_commercial_rates(db_session, vehicle_class, value, premium):
    sanlam = await _provider(db_session, "Sanlam")
    q = await compute_motor_premium(db_session, sanlam, _answers(vehicle_class=vehicle_class, value=value, tonnage=5))
    assert q.base_premium == Decimal(premium)


async def test_sanlam_tour_vehicles_and_commercial_extras(db_session):
    sanlam = await _provider(db_session, "Sanlam")
    tsv = await compute_motor_premium(db_session, sanlam, _answers(usage="psv", psv_type="tour_van", value=1000000))
    assert tsv.base_premium == Decimal("60000.00")  # 6%
    own = await compute_motor_premium(db_session, sanlam, _answers(vehicle_class="motor_commercial_own_goods", value=2000000, seating_capacity=3))
    assert "excess_protector" not in _optional(own) and "pvt" not in _optional(own)  # 4.5% includes both
    assert _optional(own)["excess_protector_partial_theft"] == Decimal("10000.00")  # 0.5% of 2M
    assert _optional(own)["pll"] == Decimal("1500.00")  # KES 500 x 3 passengers
    assert any("Own Damage excess protector (included)" in label for label in _free_labels(own))
    school = await compute_motor_premium(db_session, sanlam, _answers(vehicle_class="school_bus", value=2000000, seating_capacity=30))
    assert _optional(school)["pll"] == Decimal("7500.00")  # institutional PLL is KES 250 x 30
    assert {e["peril"]: e["label"] for e in own.excesses}["novice_driver"].startswith("Novice driver (below 2 years")
    cartage = await compute_motor_premium(db_session, sanlam, _answers(vehicle_class="motor_commercial_general_cartage", value=3000000))
    assert {e["peril"]: e["label"] for e in cartage.excesses}["novice_driver"].startswith("Novice driver (below 5 years")


async def test_sanlam_online_cabs(db_session):
    sanlam = await _provider(db_session, "Sanlam")
    cab = _answers(usage="psv", psv_type="taxi_online", seating_capacity=4)
    low = await compute_motor_premium(db_session, sanlam, {**cab, "value": 1000000})
    assert low.base_premium == Decimal("75000.00")  # 6.5% = 65,000 -> min 75,000
    high = await compute_motor_premium(db_session, sanlam, {**cab, "value": 2000000})
    assert high.base_premium == Decimal("130000.00")
    assert _optional(low) == {"pll": Decimal("2000.00")}  # KES 500 x 4; no excess protector, PVT is included
    assert any("(included)" in label for label in _free_labels(low))
    with pytest.raises(RateCardIneligible):
        await compute_motor_premium(db_session, sanlam, {**cab, "value": 800000})      # minimum sum insured KES 850,000
    with pytest.raises(RateCardIneligible):
        await compute_motor_premium(db_session, sanlam, {**cab, "value": 1000000, "year": THIS_YEAR - 11})  # max age 10
    with pytest.raises(RateCardNotConfigured, match="referral"):                       # not an online cab
        await compute_motor_premium(db_session, sanlam, {**cab, "psv_type": "taxi_yellow", "value": 1000000})
    with pytest.raises(RateCardNotConfigured, match="no tpo rates"):
        await compute_motor_premium(db_session, sanlam, {**cab, "cover_type": "third_party", "value": 1000000})


# ============================================================================================ PIONEER (updated card)


async def test_pioneer_excess_protector_and_pvt_are_charged_below_1m_and_included_from_1m(db_session):
    pioneer = await _provider(db_session, "Pioneer")
    low = await compute_motor_premium(db_session, pioneer, _answers(value=800000))
    assert low.base_premium == Decimal("48000.00")  # 6% basic
    assert _optional(low)["excess_protector"] == Decimal("5000.00") and _optional(low)["pvt"] == Decimal("2500.00")  # 0.25% min 5,000 / 2,500
    for value, rate in ((1200000, "5"), (2000000, "4"), (3000000, "3.25"), (6000000, "3")):
        q = await compute_motor_premium(db_session, pioneer, _answers(value=value))
        assert q.base_premium == (Decimal(value) * Decimal(rate) / 100).quantize(Decimal("0.01"))
        assert "excess_protector" not in _optional(q) and "pvt" not in _optional(q)  # "5% inclusive of EP & PVT"
        assert any("excess protector (included)" in label for label in _free_labels(q))


async def test_pioneer_offers_both_courtesy_car_options_on_private_cars_only(db_session):
    pioneer = await _provider(db_session, "Pioneer")
    car = _optional(await compute_motor_premium(db_session, pioneer, _answers(value=900000)))
    assert car["courtesy_car"] == Decimal("4500.00") and car["courtesy_car_20_days"] == Decimal("7500.00")
    assert "pll" not in car  # the card lists no passenger liability for private cars
    lorry = _optional(await compute_motor_premium(db_session, pioneer, _answers(vehicle_class="motor_commercial_hybrid", value=2000000, tonnage=5)))
    assert "courtesy_car" not in lorry and "courtesy_car_20_days" not in lorry


async def test_pioneer_is_now_quoted_for_ordinary_commercial_vehicles(db_session):
    pioneer = await _provider(db_session, "Pioneer")
    # a plain "commercial" request defaults to General Cartage; Pioneer prices it on its hybrid card: 4.5%, min 50,000
    default = await compute_motor_premium(db_session, pioneer, _answers(usage="commercial", value=2000000, tonnage=5))
    assert default.base_premium == Decimal("90000.00")
    own = await compute_motor_premium(db_session, pioneer, _answers(vehicle_class="motor_commercial_own_goods", value=800000))
    assert own.base_premium == Decimal("50000.00")  # 4.5% = 36,000 -> min 50,000
    tpo = await compute_motor_premium(db_session, pioneer, _answers(usage="commercial", cover_type="third_party", tonnage=10, value=2000000))
    assert tpo.base_premium == Decimal("15000")  # 9 - 15 tonnes
    assert "excess_protector" not in _optional(default)  # included
    assert any("(included)" in label for label in _free_labels(default))


async def test_pioneer_pvt_is_included_up_to_5m_and_charged_above(db_session):
    pioneer = await _provider(db_session, "Pioneer")
    farm = _answers(vehicle_class="farm_warehouses", tonnage=5)
    small = await compute_motor_premium(db_session, pioneer, {**farm, "value": 3000000})
    assert small.base_premium == Decimal("75000.00")  # 2.5%
    assert "pvt" not in _optional(small) and _optional(small)["excess_protector"] == Decimal("15000.00")  # EP 0.5% of 3M
    big = await compute_motor_premium(db_session, pioneer, {**farm, "value": 6000000})
    assert _optional(big)["pvt"] == Decimal("15000.00")  # above KES 5M: 0.25% of 6M
    construction = await compute_motor_premium(db_session, pioneer, {**farm, "vehicle_class": "construction", "value": 1000000})
    assert construction.base_premium == Decimal("37500.00") and _optional(construction)["excess_protector"] == Decimal("5000.00")  # 3% -> 30,000 -> min 37,500; EP 0.5% min 5,000


async def test_pioneer_does_not_offer_what_the_card_says_it_does_not(db_session):
    pioneer = await _provider(db_session, "Pioneer")
    for vehicle_class in ("motorcycle_corporate_delivery", "tuktuk_corporate_delivery"):
        q = await compute_motor_premium(db_session, pioneer, _answers(vehicle_class=vehicle_class, value=300000))
        assert q.optional_extensions == []  # "No Excess Protector, No PLL"
    asked = await compute_motor_premium(
        db_session, pioneer, _answers(vehicle_class="motorcycle_corporate_delivery", value=300000, extensions=["excess_protector"])
    )
    assert asked.extensions_total == 0 and any("not configured" in a for a in asked.assumptions)
    cab = await compute_motor_premium(db_session, pioneer, _answers(usage="psv", psv_type="taxi_online", value=1000000, seating_capacity=4))
    assert cab.base_premium == Decimal("60000.00")  # 6%
    assert set(_optional(cab)) == {"pll"} and _optional(cab)["pll"] == Decimal("2000.00")  # PLL 500 a head; PVT free; no EP


async def test_pioneer_school_bus_has_both_passenger_liability_options(db_session):
    pioneer = await _provider(db_session, "Pioneer")
    q = await compute_motor_premium(db_session, pioneer, _answers(vehicle_class="school_bus", value=4000000, seating_capacity=30))
    assert q.base_premium == Decimal("140000.00")  # 3.5%
    assert _optional(q)["pll"] == Decimal("15000.00") and _optional(q)["pll_affiliated"] == Decimal("7500.00")  # 500 / 250 x 30
    assert q.data_confidence == "needs_review"  # the card contradicts itself on EP, flagged for confirmation


async def test_pioneer_yellow_and_chauffeur_taxis_are_no_longer_priced_at_uber_rates(db_session):
    pioneer = await _provider(db_session, "Pioneer")
    for psv_type in ("taxi_yellow", "taxi_chauffeur"):
        with pytest.raises(RateCardNotConfigured, match="referral"):
            await compute_motor_premium(db_session, pioneer, _answers(usage="psv", psv_type=psv_type, value=1000000))


async def test_the_original_pioneer_prices_are_unchanged(db_session):
    """Only benefits were corrected: every rate on the card is exactly what was loaded before."""
    pioneer = await _provider(db_session, "Pioneer")
    expected = {
        ("motor_private", 600000): "37500.00",   # 6% = 36,000 -> min 37,500
        ("motor_private", 6000000): "180000.00",
        ("motor_private_fleet_individual", 1000000): "30000.00",  # 3% -> min 30,000
        ("asset_zero_mileage", 2000000): "90000.00",  # 4.5%
        ("psv_tour_vehicle", 1000000): "50000.00",    # 5% = 50,000
    }
    for (vehicle_class, value), premium in expected.items():
        q = await compute_motor_premium(db_session, pioneer, _answers(usage="psv" if vehicle_class == "psv_tour_vehicle" else "private", psv_type="tour_van", vehicle_class=vehicle_class, value=value))
        assert q.base_premium == Decimal(premium), (vehicle_class, value)
    tpo = {("motor_private", "7500"), ("motor_private_fleet_individual", "6500"), ("farm_warehouses", "7500"), ("construction", "10000"),
           ("motorcycle_corporate_delivery", "3000"), ("tuktuk_corporate_delivery", "5000")}
    for vehicle_class, premium in tpo:
        q = await compute_motor_premium(db_session, pioneer, _answers(vehicle_class=vehicle_class, cover_type="third_party", value=900000))
        assert q.base_premium == Decimal(premium), vehicle_class


# ============================================================================================ the loaded providers


async def test_the_new_insurers_are_active_rate_card_providers_with_their_groups(db_session):
    from app.models.provider import InsuranceProvider
    from app.models.rate_card import RateCardVehicleGroup

    await _provider(db_session, "Heritage")
    for prefix, groups in (("Heritage", {"high_risk", "rare"}), ("Sanlam", {"declaration_of_use", "rare"})):
        provider = await db_session.scalar(select(InsuranceProvider).where(InsuranceProvider.name.like(f"{prefix}%")))
        assert provider.integration_mode == "rate_card" and provider.status == "active" and provider.supports_quote
        found = {g.code for g in (await db_session.scalars(select(RateCardVehicleGroup).where(RateCardVehicleGroup.provider_id == provider.id))).all()}
        assert found == groups
