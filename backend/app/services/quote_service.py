import asyncio
import logging
import random
import re
import string
from datetime import date

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.phone import phone_variants
from app.models.crm import Lead, LeadActivity
from app.models.customer import Customer
from app.models.provider import InsuranceProvider
from app.models.quote import Quote, QuoteRequest
from app.providers.registry import get_adapter
from app.core.config import get_settings
from app.services.rate_card_engine import RateCardIneligible, RateCardNotConfigured
from app.services.provider_scope import provider_opens_for

logger = logging.getLogger("somosure.quote_service")


def generate_reference() -> str:
    year = date.today().year
    suffix = "".join(random.choices(string.digits, k=6))
    return f"SOM-{year}-{suffix}"


_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def clean_email(value) -> str | None:
    """The email a customer typed on a quote form, ready to store - or None if they left it blank.
    A blank is fine (it is optional); something that is not an email address is refused with a
    clear message rather than being quietly dropped."""
    if not isinstance(value, str) or not value.strip():
        return None
    email = value.strip()
    if len(email) > 255 or not _EMAIL_PATTERN.match(email):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Enter a valid email address")
    return email.lower()


async def resolve_customer(db: AsyncSession, customer_id: str | None, answers: dict) -> Customer | None:
    """Resolves the customer behind a quote request.

    - If customer_id is supplied and exists (a logged-in customer), use it.
    - Otherwise, try to match or create a guest Customer from whatever
      contact details the quote form collected (e.g. motor's owner_phone /
      owner_name) - this is what lets a guest quote become a real lead
      (spec §8: guest flow shouldn't mean "no record at all").
    - If neither is available, returns None and the quote proceeds
      anonymous (no lead is created for it).
    """
    if customer_id:
        existing = await db.get(Customer, customer_id)
        if existing:
            return existing

    phone = answers.get("owner_phone") or answers.get("phone")
    name = answers.get("owner_name") or answers.get("full_name")
    # Optional. Saved on the customer record so staff have it (and can write to them).
    email = clean_email(answers.get("owner_email") or answers.get("email"))
    if not phone:
        return None

    # Match every common spelling of the same number (0712..., +254712...,
    # 254712...) so one person typing their number differently doesn't
    # become several customers. Stored numbers are never rewritten.
    guest = await db.scalar(select(Customer).where(Customer.phone.in_(phone_variants(phone))).order_by(Customer.created_at.asc()))
    if guest:
        if email and not guest.email:  # fill a gap, never overwrite an email we already hold
            guest.email = email
        return guest

    guest = Customer(full_name=name or "Guest", phone=phone, email=email, lead_source="website")
    db.add(guest)
    await db.flush()
    return guest


async def record_lead(db: AsyncSession, customer: Customer, category: str, quote_request_id) -> None:
    """Creates or advances a lead for this customer - every quote request
    should land somewhere an agent can follow up (spec §19: 'a new lead
    notification' should fire off nearly everything the customer does)."""
    lead = await db.scalar(select(Lead).where(Lead.customer_id == customer.id, Lead.stage.notin_(["won", "lost"])))
    if lead:
        lead.stage = "quote" if lead.stage in ("new", "contacted", "qualified") else lead.stage
        lead.product_interest = category
        lead.quote_request_id = quote_request_id
        activity_type = "quote_requested"
    else:
        lead = Lead(
            customer_id=customer.id,
            stage="quote",
            source=customer.lead_source or "website",
            product_interest=category,
            quote_request_id=quote_request_id,
        )
        db.add(lead)
        await db.flush()
        activity_type = "lead_created"

    db.add(LeadActivity(lead_id=lead.id, activity_type=activity_type, notes=f"Requested a {category} quote"))


async def request_quotes(
    db: AsyncSession, category: str, answers: dict, customer_id: str | None
) -> tuple[QuoteRequest, list[Quote], bool]:
    """Fan out a quote request to every active provider. If some providers
    fail, return the successful ones and flag partial failure - never break
    the whole comparison because one insurer's API is down (spec §46)."""

    customer = await resolve_customer(db, customer_id, answers)

    quote_request = QuoteRequest(
        reference=generate_reference(),
        customer_id=customer.id if customer else None,
        category=category,
        input_data=answers,
        status="routed",
    )
    db.add(quote_request)
    await db.flush()

    if customer:
        await record_lead(db, customer, category, quote_request.id)

    providers = (
        await db.scalars(select(InsuranceProvider).where(InsuranceProvider.status == "active"))
    ).all()

    any_failure = False

    async def _fetch(provider: InsuranceProvider):
        nonlocal any_failure
        adapter = get_adapter(provider)

        # 1. Demo/mock insurers never contribute unless demo mode is on.
        if adapter.is_mock and not get_settings().allow_demo_quote_categories:
            return []

        # 1b. An insurer can be set to open only for certain cases (for example PSV or Third Party only). Closed for
        #     this request means it sits out: a decision, not a failure, so no "temporarily unavailable" note.
        if not provider_opens_for(provider.quote_scope, category, answers):
            logger.info("Provider %s is not set to open for this request", provider.name)
            return []

        # 2. Skip providers that don't offer this category (for example a
        #    motor-only rate card asked for a medical quote). Not a failure.
        try:
            offered = {p.get("category") for p in await adapter.get_products()}
        except Exception:
            logger.debug("Provider %s could not list products", provider.name, exc_info=True)
            return []
        if category not in offered:
            return []

        # 3. Everything below is your original code, unchanged.
        try:
            normalized_quotes = await adapter.get_quotes_bulk(category, answers)
        except (RateCardNotConfigured, RateCardIneligible) as exc:
            # Not a failure: this insurer simply doesn't price this vehicle/cover online (e.g. it quotes that band
            # on referral, or doesn't sell Third Party Only on its own). It sits out; nothing is wrong, so the
            # customer is not told an insurer was "temporarily unavailable".
            logger.info("Provider %s does not quote this request: %s", provider.name, exc)
            return []
        except Exception:
            logger.exception("Provider %s failed to return a quote", provider.name)
            any_failure = True
            return []

        created = []
        for normalized in normalized_quotes:
            quote = Quote(
                quote_request_id=quote_request.id,
                provider_id=provider.id,
                premium=normalized.premium,
                taxes=normalized.taxes,
                fees=normalized.fees,
                total=normalized.total,
                currency=normalized.currency,
                coverage=normalized.coverage,
                exclusions=normalized.exclusions,
                deductibles=normalized.deductibles,
                payment_options=normalized.payment_options,
                provider_metadata=normalized.metadata,
                underlying_provider_name=normalized.underlying_provider_name,
                is_mock=normalized.is_mock,
                valid_until=normalized.valid_until,
            )
            db.add(quote)
            created.append(quote)
        return created

    results = await asyncio.gather(*[_fetch(p) for p in providers])
    quotes = [q for batch in results for q in batch]

    quote_request.status = "quoted" if quotes else "partial_failure"
    await db.commit()
    await db.refresh(quote_request)
    for q in quotes:
        await db.refresh(q)

    return quote_request, quotes, any_failure
