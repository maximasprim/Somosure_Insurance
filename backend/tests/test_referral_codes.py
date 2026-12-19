"""A referral code typed by hand is credited and rewarded exactly like the same code arriving through a referral
link. Needs the same real Postgres as the rest of the suite."""

from itertools import count

import pytest
from sqlalchemy import select

from tests.test_affiliate import _commission, _enable, _policy

_ids = count(1)
CHECK = "/api/v1/referrals/check"


async def _customer(db_session, name, prefix):
    from app.models.customer import Customer

    n = next(_ids)
    customer = Customer(full_name=f"{name} {n}", phone=f"{prefix}{n:06d}")
    db_session.add(customer)
    await db_session.commit()
    return customer


async def _single_use_code(db_session, name="Sharer"):
    from app.services.referral_service import get_or_create_referral_code

    referrer = await _customer(db_session, name, "0711")
    return referrer, (await get_or_create_referral_code(db_session, str(referrer.id))).code


async def _affiliate_code(db_session, name="Partner"):
    from app.services.affiliate_service import enroll_affiliate

    referrer = await _customer(db_session, name, "0712")
    return referrer, (await enroll_affiliate(db_session, referrer.id)).code


# ------------------------------------------------------------ tidying what was typed


def test_a_typed_code_is_tidied_the_way_a_links_code_is():
    from app.services.referral_service import clean_code

    assert clean_code("SOMAB12CD") == "SOMAB12CD"
    assert clean_code("  som-ab12 cd ") == "SOMAB12CD"
    assert clean_code("aff_3k9x2a\n") == "AFF3K9X2A"
    assert clean_code("") == "" and clean_code(None) == "" and clean_code("--  ") == ""
    assert len(clean_code("A" * 60)) == 20


# ------------------------------------------------------------ the check the pages use


async def test_check_says_yes_for_an_unused_code_however_it_is_typed(client, db_session):
    _, single = await _single_use_code(db_session)
    _, affiliate = await _affiliate_code(db_session)
    for code in (single, single.lower(), f" {single[:3]}-{single[3:]} ", affiliate, affiliate.lower()):
        res = await client.get(CHECK, params={"code": code})
        assert res.status_code == 200 and res.json() == {"valid": True}, code


async def test_check_says_no_for_unknown_empty_used_or_suspended_codes(client, db_session):
    from app.models.affiliate import Affiliate
    from app.services.referral_service import attribute_referrer

    assert (await client.get(CHECK, params={"code": "NOPE123"})).json() == {"valid": False}
    assert (await client.get(CHECK)).json() == {"valid": False}
    assert (await client.get(CHECK, params={"code": "  "})).json() == {"valid": False}

    # a single-use code stops being valid once a friend has used it
    _, single = await _single_use_code(db_session)
    friend = await _customer(db_session, "Friend", "0713")
    assert await attribute_referrer(db_session, single, str(friend.id)) is not None
    assert (await client.get(CHECK, params={"code": single})).json() == {"valid": False}

    # a suspended affiliate's code is not credited, so it is not valid either
    referrer, affiliate_code = await _affiliate_code(db_session)
    row = await db_session.scalar(select(Affiliate).where(Affiliate.code == affiliate_code))
    row.status = "suspended"
    await db_session.commit()
    assert (await client.get(CHECK, params={"code": affiliate_code})).json() == {"valid": False}


async def test_check_never_says_whose_code_it_is(client, db_session):
    referrer, code = await _single_use_code(db_session, name="Private Person")
    body = (await client.get(CHECK, params={"code": code})).json()
    assert set(body) == {"valid"}


async def test_check_agrees_with_what_attribution_really_does(client, db_session):
    """If the page says a code is fine, using it must really credit the referrer - and the other way round."""
    from app.services.referral_service import attribute_referrer

    _, good = await _single_use_code(db_session)
    shown = (await client.get(CHECK, params={"code": good})).json()["valid"]
    buyer = await _customer(db_session, "Buyer", "0714")
    assert shown is True and await attribute_referrer(db_session, good, str(buyer.id)) is not None

    shown = (await client.get(CHECK, params={"code": "ZZZ999"})).json()["valid"]
    other = await _customer(db_session, "Other", "0715")
    assert shown is False and await attribute_referrer(db_session, "ZZZ999", str(other.id)) is None


# ------------------------------------------------------------ typed == link


@pytest.mark.parametrize("make_code", [_single_use_code, _affiliate_code], ids=["single-use", "affiliate"])
async def test_a_messy_typed_code_credits_the_referrer_like_the_clean_code_from_a_link(db_session, make_code):
    from app.services.referral_service import attribute_referrer

    referrer, code = await make_code(db_session)
    friend = await _customer(db_session, "Typist", "0716")
    typed = f"  {code[:3].lower()} - {code[3:].lower()} "

    referral = await attribute_referrer(db_session, typed, str(friend.id))
    assert referral is not None
    assert referral.referrer_customer_id == referrer.id and referral.referred_customer_id == friend.id


async def test_a_typed_code_at_registration_works_with_spaces_and_lowercase(client, db_session):
    from app.models.referral import Referral

    _, code = await _single_use_code(db_session)
    res = await client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Typed At Signup", "email": f"typed{next(_ids)}@example.com", "password": "supersecret1",
            "referral_code": f" {code.lower()[:3]} {code.lower()[3:]}",
        },
    )
    assert res.status_code == 201
    referral = await db_session.scalar(select(Referral).where(Referral.code == code))
    await db_session.refresh(referral)
    assert referral.referred_customer_id is not None


async def test_a_code_sent_with_a_quote_request_is_credited_even_if_it_was_typed_untidily(client, db_session, seeded_providers):
    from app.models.referral import Referral

    _, code = await _single_use_code(db_session)
    n = next(_ids)
    res = await client.post(
        "/api/v1/quotes",
        json={
            "category": "medical", "answers": {"phone": f"0717{n:06d}", "full_name": "Quote Typist"},
            "referral_code": f"{code.lower()[:3]}-{code.lower()[3:]}",
        },
    )
    assert res.status_code == 200
    referral = await db_session.scalar(select(Referral).where(Referral.code == code))
    await db_session.refresh(referral)
    assert str(referral.referred_customer_id) == res.json()["customer_id"]


# ------------------------------------------------------------ the rewards are the same


@pytest.mark.parametrize("make_code", [_single_use_code, _affiliate_code], ids=["single-use", "affiliate"])
async def test_a_typed_code_earns_exactly_what_a_link_earns(db_session, seeded_providers, make_code):
    """Two friends buy the same policy: one arrives by link (clean code), one types the code untidily. Same
    commission, same rate, same status - and the same single-policy rule applies to both."""
    from app.services.affiliate_service import record_rewards_for_policy
    from app.services.referral_service import attribute_referrer

    await _enable(db_session)
    outcomes = []
    for how in ("link", "typed"):
        referrer, code = await make_code(db_session, name=f"Referrer {how}")
        buyer = await _customer(db_session, f"Buyer {how}", "0718")
        used = code if how == "link" else f" {code.lower()[:3]} {code.lower()[3:]} "
        assert await attribute_referrer(db_session, used, str(buyer.id)) is not None

        policy = await _policy(db_session, seeded_providers[0], buyer, premium="20000.00")
        await record_rewards_for_policy(db_session, policy.id)
        commission = await _commission(db_session, policy.id)
        assert commission is not None and commission.referrer_customer_id == referrer.id
        outcomes.append((commission.commission_amount, commission.rate_type, commission.rate_value, commission.status))

    assert outcomes[0] == outcomes[1]
    assert outcomes[0][0] == 1000  # 5% of 20,000, per the default rate set above


async def test_a_typed_code_cannot_be_used_by_the_referrer_or_by_an_existing_customer(db_session, seeded_providers):
    from app.services.referral_service import attribute_referrer

    referrer, code = await _affiliate_code(db_session)
    assert await attribute_referrer(db_session, f" {code.lower()} ", str(referrer.id), raise_on_self=False) is None

    existing = await _customer(db_session, "Existing", "0719")
    await _policy(db_session, seeded_providers[0], existing)
    assert await attribute_referrer(db_session, code.lower(), str(existing.id)) is None
