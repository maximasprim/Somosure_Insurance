"""Choosing when an insurer opens (e.g. AMACO only for PSV and Third Party requests).

The rule itself is checked on its own first, then end to end: through the admin API that staff use to set it and the
real /quotes endpoint a customer's quote goes through, against the seeded rate cards."""

import uuid

import pytest
from sqlalchemy import select

from app.services.provider_scope import closed_reason, provider_opens_for, stored_table, vehicle_group_of
from tests.test_sales_import_api import _admin, _auth, _make_user

BASE = "/api/v1/admin/rate-cards"

# "PSV or third party only": every vehicle may take Third Party; only PSV may take Comprehensive too.
PSV_OR_THIRD_PARTY = {
    "open_for": {"psv": ["comprehensive", "tpo"], "private": ["tpo"], "commercial": ["tpo"], "specialised": ["tpo"]}
}


# ------------------------------------------------------------------ the rule on its own


@pytest.mark.parametrize("scope", [None, {}, {"open_for": None}, {"open_for": {}}, "nonsense", {"open_for": "all"}, {"open_for": []}])
def test_no_setting_or_an_unusable_one_means_open_for_everything(scope):
    # Unusable stored data must never silently shut an insurer out of every quote.
    for answers in ({"usage": "private", "cover_type": "comprehensive"}, {"usage": "psv", "cover_type": "third_party"}):
        assert provider_opens_for(scope, "motor", answers) is True
    assert closed_reason(scope, "motor", {"usage": "private"}) is None


def test_only_motor_is_ever_restricted():
    # other products carry no vehicle or cover type, so a motor setting must not hide the insurer from them
    for category in ("travel", "medical", "life", "property", "personal_accident"):
        assert provider_opens_for(PSV_OR_THIRD_PARTY, category, {}) is True


@pytest.mark.parametrize(
    "answers, expected",
    [
        ({"usage": "private", "cover_type": "comprehensive"}, False),
        ({"usage": "private"}, False),  # cover type left out means comprehensive, as the pricing engine reads it
        ({"usage": "private", "cover_type": "third_party"}, True),
        ({"usage": "private", "cover_type": "third_party_fire_theft"}, True),  # also "third party" to the engine
        ({"usage": "commercial", "cover_type": "comprehensive"}, False),
        ({"usage": "commercial", "cover_type": "third_party"}, True),
        ({"usage": "psv", "psv_type": "matatu", "cover_type": "comprehensive"}, True),
        ({"usage": "psv", "psv_type": "taxi_online", "cover_type": "third_party"}, True),
        ({"vehicle_class": "school_bus", "usage": "psv", "cover_type": "comprehensive"}, False),  # specialised
        ({"vehicle_class": "school_bus", "usage": "psv", "cover_type": "third_party"}, True),
        ({"vehicle_class": "motorcycle_own_use", "cover_type": "comprehensive"}, False),
    ],
)
def test_the_amaco_example_psv_or_third_party_only(answers, expected):
    assert provider_opens_for(PSV_OR_THIRD_PARTY, "motor", answers) is expected


@pytest.mark.parametrize(
    "answers, group",
    [
        ({}, "private"),
        ({"usage": "PSV"}, "psv"),
        ({"usage": "commercial"}, "commercial"),
        ({"usage": "something-new"}, "private"),  # the engine prices anything else as a private car
        # an explicit class wins over `usage`, exactly as it does when the engine picks the rate card
        ({"usage": "private", "vehicle_class": "psv_taxi"}, "psv"),
        ({"usage": "psv", "vehicle_class": "motor_private"}, "private"),
        ({"usage": "private", "vehicle_class": "motor_private_fleet_corporate"}, "private"),
        ({"usage": "private", "vehicle_class": "motor_commercial_prime_mover"}, "commercial"),
        ({"usage": "private", "vehicle_class": "merchant_commercial_hybrid"}, "commercial"),
        ({"usage": "private", "vehicle_class": "tractor_special_type"}, "specialised"),
        ({"usage": "commercial", "vehicle_class": "driving_school"}, "specialised"),
    ],
)
def test_vehicles_are_grouped_the_way_the_pricing_engine_resolves_them(answers, group):
    assert vehicle_group_of(answers) == group


def test_a_group_the_setting_does_not_mention_is_closed_and_the_reason_is_in_words():
    only_psv = {"open_for": {"psv": ["comprehensive"]}}
    assert provider_opens_for(only_psv, "motor", {"usage": "private", "cover_type": "third_party"}) is False
    assert provider_opens_for(only_psv, "motor", {"usage": "psv", "cover_type": "third_party"}) is False
    assert provider_opens_for(only_psv, "motor", {"usage": "psv", "cover_type": "comprehensive"}) is True
    reason = closed_reason(only_psv, "motor", {"usage": "private", "cover_type": "comprehensive"})
    assert "private comprehensive" in reason and "customers will not see it" in reason
    assert stored_table(only_psv) == {"psv": ["comprehensive"]}


# ------------------------------------------------------------------ setting it through the admin API


async def test_the_setting_is_validated_and_only_staff_can_use_it(client, db_session):
    from app.db.seed import seed_rate_cards
    from app.models.provider import InsuranceProvider

    await seed_rate_cards(db_session)
    await db_session.commit()
    amaco = await db_session.scalar(select(InsuranceProvider).where(InsuranceProvider.name.like("AMACO%")))
    url = f"{BASE}/providers/{amaco.id}/quote-scope"

    # not signed in / a customer: no
    assert (await client.get(url)).status_code == 401
    customer = await _make_user(client, db_session, "cust-scope@example.com", "supersecret1", "customer")
    assert (await client.get(url, headers=_auth(customer))).status_code == 403
    assert (await client.put(url, json={"open_for": None}, headers=_auth(customer))).status_code == 403

    token = await _admin(client, db_session)
    headers = _auth(token)
    assert (await client.get(f"{BASE}/providers/{uuid.uuid4()}/quote-scope", headers=headers)).status_code == 404

    # nothing set yet: open for everything
    assert (await client.get(url, headers=headers)).json() == {"open_for": None}

    # bad settings are refused, and never stored
    for bad in (
        {"open_for": {}},                               # would hide the insurer from every motor quote
        {"open_for": {"private": []}},                  # same thing, spelled differently
        {"open_for": {"bogus": ["tpo"]}},               # not a kind of vehicle
        {"open_for": {"private": ["gold"]}},            # not a cover type
        {"open_for": {"private": "tpo"}},               # not a list
    ):
        assert (await client.put(url, json=bad, headers=headers)).status_code == 422, bad
    await db_session.refresh(amaco)
    assert amaco.quote_scope is None

    # a good one is stored tidily (duplicates dropped, cover types in their usual order, empty groups dropped)
    res = await client.put(
        url, json={"open_for": {"psv": ["tpo", "comprehensive", "tpo"], "private": ["tpo"], "commercial": []}}, headers=headers
    )
    assert res.status_code == 200
    assert res.json() == {"open_for": {"psv": ["comprehensive", "tpo"], "private": ["tpo"]}}
    await db_session.refresh(amaco)
    assert amaco.quote_scope == {"open_for": {"psv": ["comprehensive", "tpo"], "private": ["tpo"]}}
    assert (await client.get(url, headers=headers)).json() == res.json()

    # and removing the restriction puts it back to NULL, i.e. open for everything
    assert (await client.put(url, json={"open_for": None}, headers=headers)).json() == {"open_for": None}
    await db_session.refresh(amaco)
    assert amaco.quote_scope is None


# ------------------------------------------------------------------ what a customer is actually shown
# One test function on purpose: it drives the real /quotes endpoint, whose insurers open their own database
# connections, so (like test_quote_declines_are_not_failures) it is kept to a single event loop.


async def test_an_insurer_set_to_psv_or_third_party_only_is_asked_only_for_those(client, db_session):
    from app.core.database import engine
    from app.db.seed import seed_rate_cards
    from app.models.provider import InsuranceProvider

    # The rate-card insurers read their products through the app's own connection pool. A test that ran before this
    # one lives on a different event loop, and its pooled connections would make those reads fail quietly (motor then
    # looks "coming soon"). Start from a clean pool so this test does not depend on what ran before it.
    await engine.dispose()

    await seed_rate_cards(db_session)
    await db_session.commit()
    amaco = await db_session.scalar(select(InsuranceProvider).where(InsuranceProvider.name.like("AMACO%")))
    token = await _admin(client, db_session)

    counter = iter(range(1000))

    async def who_quotes(**answers):
        body = {"category": "motor", "answers": {"owner_phone": f"0700020{next(counter):03d}", "owner_name": "Scope Probe", "year": 2022, "make": "Toyota", "model": "Vitz", "value": 2300000, **answers}}
        res = await client.post("/api/v1/quotes", json=body)
        assert res.status_code == 200, res.text
        data = res.json()
        return {q["provider_name"].split()[0] for q in data["quotes"]}, data["note"]

    cases = {
        "private comp": dict(usage="private", cover_type="comprehensive"),
        "private tpo": dict(usage="private", cover_type="third_party"),
        "private tpft": dict(usage="private", cover_type="third_party_fire_theft"),
        "commercial comp": dict(usage="commercial", tonnage=3, cover_type="comprehensive"),
        "commercial tpo": dict(usage="commercial", tonnage=3, cover_type="third_party"),
        "psv comp": dict(usage="psv", psv_type="taxi_online", cover_type="comprehensive"),
        "psv tpo": dict(usage="psv", psv_type="taxi_online", cover_type="third_party"),
        "school bus comp": dict(usage="psv", vehicle_class="school_bus", cover_type="comprehensive"),
    }

    # before any setting: AMACO quotes for all of them, exactly as it always has
    before = {label: (await who_quotes(**a))[0] for label, a in cases.items()}
    assert all("AMACO" in names for names in before.values())

    res = await client.put(f"{BASE}/providers/{amaco.id}/quote-scope", json=PSV_OR_THIRD_PARTY, headers=_auth(token))
    assert res.status_code == 200

    after = {}
    for label, a in cases.items():
        names, note = await who_quotes(**a)
        after[label] = names
        assert note is None, f"{label}: a closed insurer is a decision, not a failure - no 'unavailable' banner"

    # AMACO sits out the comprehensive private/commercial/specialised requests...
    for label in ("private comp", "commercial comp", "school bus comp"):
        assert "AMACO" not in after[label], label
    # ...and still opens for every third party request and for PSV comprehensive
    for label in ("private tpo", "private tpft", "commercial tpo", "psv comp", "psv tpo"):
        assert "AMACO" in after[label], label
    # nobody else is affected: every other insurer quotes exactly who it quoted before
    for label in cases:
        assert after[label] - {"AMACO"} == before[label] - {"AMACO"}, label

    # staff previewing a price are told when customers would not get to see it
    answers = {"value": 2300000, "usage": "private", "cover_type": "comprehensive"}
    closed = await client.post(f"{BASE}/providers/{amaco.id}/preview", json={"answers": answers}, headers=_auth(token))
    assert closed.status_code == 200 and closed.json()["shown_to_customers"] is False
    assert "private comprehensive" in closed.json()["closed_reason"]
    opened = await client.post(f"{BASE}/providers/{amaco.id}/preview", json={"answers": {**answers, "cover_type": "third_party"}}, headers=_auth(token))
    assert opened.json()["shown_to_customers"] is True and opened.json()["closed_reason"] is None

    # removing the setting brings AMACO straight back
    await client.put(f"{BASE}/providers/{amaco.id}/quote-scope", json={"open_for": None}, headers=_auth(token))
    assert "AMACO" in (await who_quotes(**cases["private comp"]))[0]
