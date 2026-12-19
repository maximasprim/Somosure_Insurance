"""Reusable customer codes: with the switch on, an ordinary customer's referral code brings in any number of
friends, each credited and rewarded on their own, like an affiliate's code. With it off (the default) nothing has
changed: one friend per code. Needs the same real Postgres as the rest of the suite."""

from itertools import count

from sqlalchemy import select

from tests.test_affiliate import _commission, _enable, _policy, _staff_token

_ids = count(1)
BASE = "/api/v1/admin/affiliate-program"


async def _customer(db_session, name, prefix="0731"):
    from app.models.customer import Customer

    n = next(_ids)
    customer = Customer(full_name=f"{name} {n}", phone=f"{prefix}{n:06d}")
    db_session.add(customer)
    await db_session.commit()
    return customer


async def _switch(db_session, on: bool):
    from app.services.affiliate_service import get_affiliate_settings

    settings = await get_affiliate_settings(db_session)
    settings.reusable_customer_codes = on
    await db_session.commit()


async def _sharer_with_code(db_session):
    from app.services.referral_service import get_or_create_referral_code

    sharer = await _customer(db_session, "Sharer")
    return sharer, (await get_or_create_referral_code(db_session, str(sharer.id))).code


# ------------------------------------------------------------ the switch


async def test_the_switch_is_off_by_default_and_a_code_still_serves_one_friend(db_session):
    from app.services.affiliate_service import get_affiliate_settings
    from app.services.referral_service import attribute_referrer

    assert (await get_affiliate_settings(db_session)).reusable_customer_codes is False
    await _switch(db_session, False)
    _, code = await _sharer_with_code(db_session)
    first, second = await _customer(db_session, "First"), await _customer(db_session, "Second")

    assert (await attribute_referrer(db_session, code, str(first.id))).referred_customer_id == first.id
    assert await attribute_referrer(db_session, code, str(second.id)) is None  # used up, as before


async def test_when_on_one_code_brings_in_many_friends_each_with_their_own_referral(db_session):
    from app.models.referral import Referral
    from app.services.referral_service import attribute_referrer

    await _switch(db_session, True)
    sharer, code = await _sharer_with_code(db_session)
    friends = [await _customer(db_session, f"Friend {i}") for i in range(3)]

    referrals = [await attribute_referrer(db_session, code, str(f.id)) for f in friends]
    assert all(r is not None for r in referrals)
    assert len({r.id for r in referrals}) == 3
    assert all(r.referrer_customer_id == sharer.id for r in referrals)
    assert [r.referred_customer_id for r in referrals] == [f.id for f in friends]
    assert all(r.code != code for r in referrals)  # each friend's own row has its own code

    # the shareable code itself is untouched: still open, still the one the customer sees
    original = await db_session.scalar(select(Referral).where(Referral.code == code))
    await db_session.refresh(original)
    assert original.referred_customer_id is None and original.status == "pending"


async def test_the_customer_keeps_seeing_the_same_code_and_the_page_check_stays_yes(client, db_session):
    from app.services.referral_service import attribute_referrer, get_or_create_referral_code

    await _switch(db_session, True)
    sharer, code = await _sharer_with_code(db_session)
    friend = await _customer(db_session, "Friend")
    await attribute_referrer(db_session, code, str(friend.id))

    assert (await get_or_create_referral_code(db_session, str(sharer.id))).code == code
    assert (await client.get("/api/v1/referrals/check", params={"code": code})).json() == {"valid": True}


async def test_the_safeguards_still_apply_when_on(db_session, seeded_providers):
    from app.services.referral_service import attribute_referrer

    await _switch(db_session, True)
    sharer, code = await _sharer_with_code(db_session)

    assert await attribute_referrer(db_session, code, str(sharer.id), raise_on_self=False) is None  # not your own

    existing = await _customer(db_session, "Existing")
    await _policy(db_session, seeded_providers[0], existing)
    assert await attribute_referrer(db_session, code, str(existing.id)) is None  # new customers only

    newcomer = await _customer(db_session, "Newcomer")
    assert await attribute_referrer(db_session, code, str(newcomer.id)) is not None
    _, other_code = await _sharer_with_code(db_session)
    assert await attribute_referrer(db_session, other_code, str(newcomer.id)) is None  # one referrer each


async def test_turning_it_off_again_goes_back_to_one_friend_per_code(db_session):
    from app.services.referral_service import attribute_referrer

    await _switch(db_session, True)
    _, code = await _sharer_with_code(db_session)
    first, second, third = [await _customer(db_session, n) for n in ("A", "B", "C")]
    assert await attribute_referrer(db_session, code, str(first.id)) is not None
    assert await attribute_referrer(db_session, code, str(second.id)) is not None

    await _switch(db_session, False)
    assert await attribute_referrer(db_session, code, str(third.id)) is not None  # the open code serves one more...
    fourth = await _customer(db_session, "D")
    assert await attribute_referrer(db_session, code, str(fourth.id)) is None  # ...then it is used up again


# ------------------------------------------------------------ rewards


async def test_every_friend_who_buys_earns_the_sharer_their_own_commission(db_session, seeded_providers):
    from app.services.affiliate_service import record_rewards_for_policy
    from app.services.referral_service import attribute_referrer

    await _enable(db_session)  # program on, 5% default
    await _switch(db_session, True)
    sharer, code = await _sharer_with_code(db_session)

    commissions = []
    for premium in ("20000.00", "30000.00"):
        friend = await _customer(db_session, "Buyer")
        assert await attribute_referrer(db_session, code, str(friend.id)) is not None
        policy = await _policy(db_session, seeded_providers[0], friend, premium=premium)
        await record_rewards_for_policy(db_session, policy.id)
        commissions.append(await _commission(db_session, policy.id))

    assert all(c is not None and c.referrer_customer_id == sharer.id for c in commissions)
    assert [c.commission_amount for c in commissions] == [1000, 1500]  # 5% of each policy, separately
    assert len({c.referral_id for c in commissions}) == 2  # two referrals, two commissions


async def test_with_it_off_the_second_buyer_earns_the_sharer_nothing(db_session, seeded_providers):
    from app.services.affiliate_service import record_rewards_for_policy
    from app.services.referral_service import attribute_referrer

    await _enable(db_session)
    await _switch(db_session, False)
    _, code = await _sharer_with_code(db_session)
    first, second = await _customer(db_session, "First"), await _customer(db_session, "Second")
    await attribute_referrer(db_session, code, str(first.id))
    await attribute_referrer(db_session, code, str(second.id))

    first_policy = await _policy(db_session, seeded_providers[0], first)
    second_policy = await _policy(db_session, seeded_providers[0], second)
    await record_rewards_for_policy(db_session, first_policy.id)
    await record_rewards_for_policy(db_session, second_policy.id)
    assert await _commission(db_session, first_policy.id) is not None
    assert await _commission(db_session, second_policy.id) is None


# ------------------------------------------------------------ the admin setting


async def test_management_can_switch_it_on_and_off_and_others_cannot(client, db_session):
    mgr = {"Authorization": "Bearer " + await _staff_token(client, db_session, "reuse-mgr@example.com", "management")}
    fin = {"Authorization": "Bearer " + await _staff_token(client, db_session, "reuse-fin@example.com", "finance")}

    start = await client.get(f"{BASE}/settings", headers=mgr)
    assert start.status_code == 200 and start.json()["reusable_customer_codes"] is False

    on = await client.patch(f"{BASE}/settings", json={"reusable_customer_codes": True}, headers=mgr)
    assert on.status_code == 200 and on.json()["reusable_customer_codes"] is True
    assert (await client.get(f"{BASE}/settings", headers=mgr)).json()["reusable_customer_codes"] is True

    # saving other settings without sending the switch leaves it alone
    other = await client.patch(f"{BASE}/settings", json={"auto_approve": False}, headers=mgr)
    assert other.json()["reusable_customer_codes"] is True

    assert (await client.patch(f"{BASE}/settings", json={"reusable_customer_codes": False}, headers=fin)).status_code == 403
    off = await client.patch(f"{BASE}/settings", json={"reusable_customer_codes": False}, headers=mgr)
    assert off.json()["reusable_customer_codes"] is False


async def test_a_typed_code_works_for_reusable_customer_codes_too(client, db_session):
    """Typing the code (untidily) at registration credits the sharer, and a second friend can do the same."""
    from app.models.referral import Referral

    await _switch(db_session, True)
    sharer, code = await _sharer_with_code(db_session)
    for who in ("one", "two"):
        res = await client.post(
            "/api/v1/auth/register",
            json={
                "full_name": f"Typed {who}", "email": f"typed-{who}-{next(_ids)}@example.com", "password": "supersecret1",
                "referral_code": f" {code.lower()[:3]}-{code.lower()[3:]} ",
            },
        )
        assert res.status_code == 201

    rows = (await db_session.scalars(select(Referral).where(Referral.referrer_customer_id == sharer.id, Referral.referred_customer_id.is_not(None)))).all()
    assert len(rows) == 2
