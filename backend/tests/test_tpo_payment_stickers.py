"""Third Party Only is not paid annually: the first payment buys a ONE-MONTH sticker, each later monthly payment buys
the next month's, and the server refuses to take a TPO quote in one annual payment.

Quotes here come from the demo insurers; each is then given the plan options a rate-card TPO quote carries (the
pricing side of that is covered by test_tpo_and_cic_card.py), so the whole payment path runs for real.
"""

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.services import motor_terms
from tests.test_provisional_cover import _apply, _stickers, demo_quotes_and_local_storage  # noqa: F401 (autouse fixture)


async def _tpo_application(client, db_session, phone, reg):
    """A TPO application whose quote carries the monthly one-month-sticker plan, exactly as a rate-card quote does."""
    from app.models.quote import Quote
    from app.services.application_service import approve_application

    quote, customer_id, application_id, submitted = await _apply(client, db_session, phone=phone, cover="third_party", reg=reg)
    assert submitted.status_code == 200
    row = await db_session.get(Quote, quote["id"])
    plans = motor_terms.build_tpo_options(None, Decimal(str(row.total)))
    row.payment_options = {"methods": ["mpesa"], "installments_allowed": True, "plans": plans}
    row.provider_metadata = {**(row.provider_metadata or {}), "cover_type": "tpo"}
    await db_session.commit()
    await approve_application(db_session, application_id)
    return plans[0], customer_id, application_id


async def _pay_leg(client, body_or_path, **json):
    pay = await client.post(body_or_path, json=json)
    assert pay.status_code == 200, pay.text
    return pay.json()


async def _amount(db_session, pay) -> Decimal:
    """What the server really asked this payment to collect (the response doesn't repeat it)."""
    from app.models.payment import Payment

    db_session.expire_all()
    return Decimal(str((await db_session.get(Payment, pay["payment_id"])).amount))


async def _quote_total(db_session, application_id) -> Decimal:
    from app.models.application import Application
    from app.models.quote import Quote

    application = await db_session.get(Application, application_id)
    return Decimal(str((await db_session.get(Quote, application.quote_id)).total))


async def _complete(client, db_session, pay):
    done = await client.post(
        f"/api/v1/payments/{pay['provider_transaction_id']}/simulate-completion",
        params={"outcome": "successful", "amount": str(await _amount(db_session, pay))},
    )
    assert done.json()["status"] == "successful", done.text


async def _run_automations(db_session):
    from app.automation.engine import run_due_automations

    await run_due_automations(db_session)  # automation runs are scheduled, not inline: this is what makes the sticker
    db_session.expire_all()


async def test_a_tpo_quote_cannot_be_paid_as_one_annual_payment(client, db_session, seeded_providers, seeded_automation_rules):
    plan, customer_id, application_id = await _tpo_application(client, db_session, "0700000501", "KDB 501A")

    refused = await client.post(
        "/api/v1/payments/initiate",
        json={"application_id": application_id, "customer_id": customer_id, "amount": "99999", "phone": "0700000501", "method": "mpesa"},
    )
    assert refused.status_code == 409 and "paid monthly" in refused.json()["detail"]

    explicit_full = await client.post(
        "/api/v1/payments/initiate",
        json={"application_id": application_id, "customer_id": customer_id, "amount": "99999", "phone": "0700000501", "method": "mpesa", "plan_code": "full"},
    )
    assert explicit_full.status_code == 409


async def test_the_first_tpo_payment_buys_a_one_month_sticker_not_the_whole_term(client, db_session, seeded_providers, seeded_automation_rules):
    from app.models.policy import Policy

    plan, customer_id, application_id = await _tpo_application(client, db_session, "0700000502", "KDB 502B")
    pay = await _pay_leg(
        client, "/api/v1/payments/initiate",
        application_id=application_id, customer_id=customer_id, amount="1", phone="0700000502", method="mpesa",
        plan_code=plan["plan_code"], installments=plan["installments"],
    )
    charged = await _amount(db_session, pay)
    # the WHOLE quoted TPO amount (premium + taxes + stamp duty) buys the first month - it is not divided by twelve
    assert charged == await _quote_total(db_session, application_id) == Decimal(plan["due_now"])
    assert {Decimal(leg["amount"]) for leg in plan["schedule"]} == {charged}
    await _complete(client, db_session, pay)
    await _run_automations(db_session)

    policy = await db_session.scalar(select(Policy).where(Policy.application_id == application_id))
    today = date.today()
    stickers = await _stickers(db_session, policy)
    assert policy.status == "active" and policy.end_date == today + timedelta(days=365)  # the policy itself runs a year
    assert len(stickers) == 1
    assert (stickers[0].valid_from, stickers[0].valid_to) == (today, motor_terms.add_months(today, 1) - timedelta(days=1))


async def test_each_following_monthly_payment_buys_the_next_months_sticker(client, db_session, seeded_providers, seeded_automation_rules):
    from app.models.policy import Policy

    plan, customer_id, application_id = await _tpo_application(client, db_session, "0700000503", "KDB 503C")
    first = await _pay_leg(
        client, "/api/v1/payments/initiate",
        application_id=application_id, customer_id=customer_id, amount="1", phone="0700000503", method="mpesa",
        plan_code=plan["plan_code"], installments=plan["installments"],
    )
    await _complete(client, db_session, first)
    second = await _pay_leg(client, f"/api/v1/payments/{first['payment_id']}/next-installment", phone="0700000503")
    assert await _amount(db_session, second) == await _amount(db_session, first)  # the same full amount every month
    await _complete(client, db_session, second)
    await _run_automations(db_session)

    policy = await db_session.scalar(select(Policy).where(Policy.application_id == application_id))
    today = date.today()
    windows = sorted((s.valid_from, s.valid_to) for s in await _stickers(db_session, policy))
    assert windows == [
        (today, motor_terms.add_months(today, 1) - timedelta(days=1)),
        (motor_terms.add_months(today, 1), motor_terms.add_months(today, 2) - timedelta(days=1)),
    ]


async def test_comprehensive_cover_is_unchanged_it_can_still_be_paid_in_full(client, db_session, seeded_providers, seeded_automation_rules):
    """Nothing about TPO leaks into comprehensive: a plain quote still pays in one go and its sticker covers the term."""
    from app.models.policy import Policy
    from app.services.application_service import approve_application

    quote, customer_id, application_id, submitted = await _apply(client, db_session, phone="0700000504", valuation=True, reg="KDB 504D")
    assert submitted.status_code == 200
    await approve_application(db_session, application_id)
    pay = await _pay_leg(
        client, "/api/v1/payments/initiate",
        application_id=application_id, customer_id=customer_id, amount=quote["total"], phone="0700000504", method="mpesa",
    )
    assert await _amount(db_session, pay) == Decimal(str(quote["total"]))
    await _complete(client, db_session, pay)
    await _run_automations(db_session)

    policy = await db_session.scalar(select(Policy).where(Policy.application_id == application_id))
    stickers = await _stickers(db_session, policy)
    assert len(stickers) == 1 and (stickers[0].valid_from, stickers[0].valid_to) == (None, None)


async def test_a_tpo_quote_saved_under_the_old_split_still_charges_the_full_monthly_amount(client, db_session, seeded_providers, seeded_automation_rules):
    """A TPO quote made while the plan divided the total by twelve must not charge a twelfth: the amount is rebuilt
    from the quote's own total when the payment is made."""
    from app.models.application import Application
    from app.models.quote import Quote

    plan, customer_id, application_id = await _tpo_application(client, db_session, "0700000505", "KDB 505E")
    application = await db_session.get(Application, application_id)
    quote = await db_session.get(Quote, application.quote_id)
    total = Decimal(str(quote.total))
    old_plan = {**plan, "due_now": str((total / 12).quantize(Decimal("0.01"))),
                "schedule": [{**leg, "amount": str((total / 12).quantize(Decimal("0.01")))} for leg in plan["schedule"]]}
    quote.payment_options = {"methods": ["mpesa"], "installments_allowed": True, "plans": [old_plan]}
    await db_session.commit()

    pay = await _pay_leg(
        client, "/api/v1/payments/initiate",
        application_id=application_id, customer_id=customer_id, amount="1", phone="0700000505", method="mpesa",
        plan_code=old_plan["plan_code"], installments=old_plan["installments"],
    )
    assert await _amount(db_session, pay) == total  # the full amount, not total / 12
