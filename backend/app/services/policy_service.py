import logging
from datetime import date, timedelta

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.automation.engine import emit_event
from app.models.application import Application
from app.models.policy import Policy, PolicyEvent
from app.models.provider import InsuranceProvider
from app.models.quote import Quote, QuoteRequest
from app.providers.registry import get_adapter
from app.services import provisional_cover


async def issue_policy(
    db: AsyncSession, application_id: str, sticker_window: tuple[date, date] | None = None
) -> Policy:
    """`sticker_window` is set when the first payment was one leg of a pay-a-month-for-a-month-of-sticker plan
    (every Third Party Only policy): the first sticker then covers just that month, like each later one,
    instead of the whole term."""
    application = await db.get(Application, application_id)
    if not application:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Application not found")
    if application.status not in ("submitted", "approved"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Application must be submitted and approved before issuance")

    quote = await db.get(Quote, application.quote_id)
    provider = await db.get(InsuranceProvider, quote.provider_id)
    adapter = get_adapter(provider)
    quote_request = await db.get(QuoteRequest, quote.quote_request_id)

    result = await adapter.issue_policy(application.provider_reference or application.reference)

    # Comprehensive cover with no valuation report: same policy and premium, but only a one-month sticker, and the policy
    # is marked so the premium can be reconciled once the report arrives (services/provisional_cover.py).
    provisional = await provisional_cover.lacks_valuation(db, application, quote, quote_request)
    sticker_from, sticker_to = provisional_cover.cover_window(date.today())

    policy = Policy(
        policy_number=result.policy_number,
        application_id=application.id,
        provider_id=provider.id,
        product_id=quote.product_id,
        customer_id=application.customer_id,
        start_date=date.today(),
        end_date=date.today() + timedelta(days=365),
        premium=quote.premium,
        payment_status="pending",
        status="active" if result.status == "active" else "under_review",
        source="website",
        is_mock=result.is_mock,
        valuation_pending=provisional,
        valuation_due=sticker_to if provisional else None,
        provisional_vehicle=provisional_cover.registration_of(quote_request) if provisional else None,
    )
    db.add(policy)
    await db.flush()

    db.add(
        PolicyEvent(
            policy_id=policy.id,
            event_type="status_changed",
            from_status=None,
            to_status=policy.status,
            metadata_json={
                "provider_reference": result.policy_number,
                "is_mock": result.is_mock,
                **({"provisional": True, "sticker_valid_to": sticker_to.isoformat()} if provisional else {}),
            },
        )
    )

    application.status = "approved"

    if policy.status == "active":
        # Fires the seeded "generate sticker on motor policy activation"
        # and "notify customer" rules - see app/db/seed.py. Nothing here
        # hardcodes what happens next; that's entirely rule-driven.
        await emit_event(
            db,
            "policy.activated",
            entity_type="policy",
            entity_id=str(policy.id),
            context={
                "policy_id": str(policy.id),
                "policy_number": policy.policy_number,
                "customer_id": str(policy.customer_id),
                "category": quote_request.category if quote_request else None,
                # A provisional policy, or the first leg of a monthly-sticker plan: the sticker covers one month,
                # not the whole term.
                **(
                    {"valid_from": sticker_from.isoformat(), "valid_to": sticker_to.isoformat(), "provisional": True}
                    if provisional
                    else (
                        {"valid_from": sticker_window[0].isoformat(), "valid_to": sticker_window[1].isoformat()}
                        if sticker_window
                        else {}
                    )
                ),
            },
        )

    await db.commit()
    await db.refresh(policy)

    from app.services.referral_service import mark_converted_if_referred

    await mark_converted_if_referred(db, str(policy.customer_id), str(policy.id))

    # Affiliate commission for whoever referred this customer. The policy is
    # already issued and saved, so nothing here may be allowed to undo or fail
    # it: any problem is logged and swallowed.
    try:
        from app.services.affiliate_service import record_rewards_for_policy

        await record_rewards_for_policy(db, str(policy.id))
    except Exception:
        logging.getLogger("somosure.affiliate").exception("Could not record referral rewards for policy %s", policy.id)
        await db.rollback()

     # If this policy was financed through Bidii Credit IPF by a loan officer's sale, open
    # that officer's commission. Same rule as above: the policy is already saved, so a
    # problem here is logged and swallowed, never allowed to fail the issuance.
    try:
        from app.services.ipf_service import record_loan_officer_commission_for_policy

        await record_loan_officer_commission_for_policy(db, str(policy.id))
    except Exception:
        logging.getLogger("somosure.ipf").exception("Could not open loan officer commission for policy %s", policy.id)
        await db.rollback()

    # A rollback (above, or inside the commission code on a rare race) expires
    # loaded objects; reload the policy so the caller can still use it.
    await db.refresh(policy)
    return policy
