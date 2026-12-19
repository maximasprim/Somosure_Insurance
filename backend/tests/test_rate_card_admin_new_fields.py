"""The admin API and the new rate-card fields (value bands, included/not-offered extras, referral and make/model
group tiers, vehicle groups): an editor that doesn't know about the new fields must not silently reset them."""

from sqlalchemy import select

from tests.test_sales_import_api import _admin, _auth

BASE = "/api/v1/admin/rate-cards"


async def _seeded(db_session):
    from app.db.seed import seed_rate_cards

    await seed_rate_cards(db_session)
    await db_session.commit()


async def _class_detail(client, db_session, token, provider_prefix, code):
    from app.models.provider import InsuranceProvider
    from app.models.rate_card import RateCardVehicleClass

    provider = await db_session.scalar(select(InsuranceProvider).where(InsuranceProvider.name.like(f"{provider_prefix}%")))
    vehicle_class = await db_session.scalar(
        select(RateCardVehicleClass).where(RateCardVehicleClass.provider_id == provider.id, RateCardVehicleClass.code == code)
    )
    res = await client.get(f"{BASE}/classes/{vehicle_class.id}", headers=_auth(token))
    assert res.status_code == 200
    return provider, res.json()


async def test_the_class_view_shows_the_new_fields(client, db_session):
    await _seeded(db_session)
    token = await _admin(client, db_session)
    _, detail = await _class_detail(client, db_session, token, "Sanlam", "motor_private")
    ep = [e for e in detail["extensions"] if e["code"] == "excess_protector"]
    assert {(e["included"], e["max_sum_insured"], e["min_sum_insured"]) for e in ep} == {(False, "1500000.00", None), (True, None, "1500000.01")}
    assert {t["risk_group"] for t in detail["tiers"]} == {None, "declaration_of_use", "rare"}
    assert any(t["refer"] for t in detail["tiers"])
    assert any(f["min_sum_insured"] is not None for f in detail["free_benefits"])
    _, taxi = await _class_detail(client, db_session, token, "Sanlam", "psv_taxi")
    assert taxi["psv_types"] == ["taxi_online"]


async def test_editing_an_extension_without_the_new_fields_keeps_included_and_its_band(client, db_session):
    await _seeded(db_session)
    token = await _admin(client, db_session)
    _, detail = await _class_detail(client, db_session, token, "Sanlam", "motor_private")
    included = next(e for e in detail["extensions"] if e["code"] == "excess_protector" and e["included"])

    # what an older admin screen sends: the old field set only
    res = await client.patch(
        f"{BASE}/extensions/{included['id']}", headers=_auth(token),
        json={"code": "excess_protector", "label": "Own Damage excess protector (renamed)", "basis": "flat", "flat_amount": "0"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["label"].endswith("(renamed)")
    assert body["included"] is True and body["min_sum_insured"] == "1500000.01"  # untouched

    # and sending them explicitly does change them
    res = await client.patch(
        f"{BASE}/extensions/{included['id']}", headers=_auth(token),
        json={"code": "excess_protector", "label": "x", "basis": "flat", "flat_amount": "0", "included": False, "min_sum_insured": "1600000"},
    )
    assert res.json()["included"] is False and res.json()["min_sum_insured"] == "1600000.00"


async def test_editing_a_tier_or_free_benefit_without_the_new_fields_keeps_them(client, db_session):
    await _seeded(db_session)
    token = await _admin(client, db_session)
    _, detail = await _class_detail(client, db_session, token, "Heritage", "motor_private")
    grouped = next(t for t in detail["tiers"] if t["risk_group"] == "high_risk")
    res = await client.patch(
        f"{BASE}/tiers/{grouped['id']}", headers=_auth(token),
        json={"cover_type": "comprehensive", "band_unit": "sum_insured", "rate_percent": "5.25", "min_value": grouped["min_value"],
              "max_value": grouped["max_value"], "min_premium": grouped["min_premium"], "tier_order": grouped["tier_order"]},
    )
    assert res.status_code == 200 and res.json()["rate_percent"] == "5.250" and res.json()["risk_group"] == "high_risk"

    _, corporate = await _class_detail(client, db_session, token, "Heritage", "motor_private_corporate")
    refer = next(t for t in corporate["tiers"] if t["refer"])
    res = await client.patch(
        f"{BASE}/tiers/{refer['id']}", headers=_auth(token),
        json={"cover_type": "comprehensive", "band_unit": "sum_insured", "label": "Corporate - referral (edited label)"},
    )
    assert res.json()["refer"] is True

    _, premier = await _class_detail(client, db_session, token, "Sanlam", "motor_private")
    windscreen = next(f for f in premier["free_benefits"] if f["code"] == "windscreen" and f["min_sum_insured"] is not None)
    res = await client.patch(
        f"{BASE}/free-benefits/{windscreen['id']}", headers=_auth(token),
        json={"code": "windscreen", "label": "Windscreen", "limit_amount": "120000", "cover_type": "comprehensive"},
    )
    assert res.json()["limit_amount"] == "120000.00" and res.json()["min_sum_insured"] == "2500000.01"


async def test_a_price_change_made_in_admin_changes_the_quote(db_session, client):
    """The admin screens are the way to fix a rate: change Heritage's 7% and the very next quote uses it."""
    from decimal import Decimal

    from app.models.rate_card import RateCardTier
    from app.services.rate_card_engine import compute_motor_premium

    await _seeded(db_session)
    token = await _admin(client, db_session)
    provider, detail = await _class_detail(client, db_session, token, "Heritage", "motor_private")
    provider_id = str(provider.id)
    tier = next(t for t in detail["tiers"] if t["cover_type"] == "comprehensive" and t["label"] == "All models, up to KES 1M")
    before = await compute_motor_premium(db_session, provider_id, {"value": 800000, "make": "Toyota", "model": "Vitz", "year": 2024})
    assert before.base_premium == Decimal("56000.00")
    await client.patch(f"{BASE}/tiers/{tier['id']}", headers=_auth(token),
                       json={"cover_type": "comprehensive", "band_unit": "sum_insured", "rate_percent": "8", "min_value": "0",
                             "max_value": "1000000", "min_premium": "50000", "tier_order": 1})
    db_session.expire_all()
    after = await compute_motor_premium(db_session, provider_id, {"value": 800000, "make": "Toyota", "model": "Vitz", "year": 2024})
    assert after.base_premium == Decimal("64000.00")  # 8%


async def test_vehicle_groups_can_be_listed_added_changed_and_removed(client, db_session):
    from app.models.provider import InsuranceProvider

    await _seeded(db_session)
    token = await _admin(client, db_session)
    provider = await db_session.scalar(select(InsuranceProvider).where(InsuranceProvider.name.like("Heritage%")))
    listed = await client.get(f"{BASE}/providers/{provider.id}/vehicle-groups", headers=_auth(token))
    assert listed.status_code == 200
    by_code = {g["code"]: g for g in listed.json()}
    assert set(by_code) == {"high_risk", "rare"} and "subaru" in by_code["high_risk"]["makes"] and by_code["rare"]["makes"] == ["porsche"]

    created = await client.post(
        f"{BASE}/providers/{provider.id}/vehicle-groups", headers=_auth(token),
        json={"code": "taxi_models", "label": "Taxi models", "makes": [], "models": ["toyota|prius"]},
    )
    assert created.status_code == 201
    dup = await client.post(f"{BASE}/providers/{provider.id}/vehicle-groups", headers=_auth(token), json={"code": "taxi_models", "label": "again"})
    assert dup.status_code == 409

    gid = created.json()["id"]
    changed = await client.patch(
        f"{BASE}/vehicle-groups/{gid}", headers=_auth(token),
        json={"code": "taxi_models", "label": "Taxi models", "makes": ["bmw"], "models": [], "max_vehicle_age_years": 8},
    )
    assert changed.status_code == 200 and changed.json()["makes"] == ["bmw"] and changed.json()["max_vehicle_age_years"] == 8
    assert (await client.delete(f"{BASE}/vehicle-groups/{gid}", headers=_auth(token))).status_code == 204
    assert (await client.delete(f"{BASE}/vehicle-groups/{gid}", headers=_auth(token))).status_code == 404

    # a group an admin adds really changes pricing: Toyota Prius is now high risk for Heritage if added to it
    high = by_code["high_risk"]
    patched = await client.patch(
        f"{BASE}/vehicle-groups/{high['id']}", headers=_auth(token),
        json={"code": "high_risk", "label": high["label"], "makes": high["makes"] + ["lexus"], "models": high["models"]},
    )
    assert "lexus" in patched.json()["makes"]
