import random
import re
import string

from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.affiliate import AFFILIATE_SETTINGS_ID, Affiliate, AffiliateSettings
from app.models.customer import Customer
from app.models.policy import Policy
from app.models.referral import Referral


def generate_referral_code() -> str:
    return "SOM" + "".join(random.choices(string.ascii_uppercase + string.digits, k=6))


def clean_code(code: str | None) -> str:
    """A code as someone typed, pasted or read it out, ready to look up: capitals, with spaces, dashes and
    anything else that isn't a letter or a digit taken out ("som-ab12 cd" -> "SOMAB12CD"). Real codes are only
    ever letters and digits, so nothing genuine is lost. A link's code is tidied the same way in the browser,
    which is what makes typing a code and following a link behave identically."""
    return re.sub(r"[^A-Z0-9]", "", (code or "").upper())[:20]


async def referral_code_is_usable(db: AsyncSession, code: str | None) -> bool:
    """Would attribute_referrer credit someone for this code right now? True for an unused single-use code or
    an active affiliate's reusable code - the very same two checks attribute_referrer makes, so the answer
    shown to a customer typing a code matches what will really happen."""
    code = clean_code(code)
    if not code:
        return False
    if await db.scalar(
        select(Referral.id).where(Referral.code == code, Referral.status == "pending", Referral.referred_customer_id.is_(None))
    ):
        return True
    return await db.scalar(select(Affiliate.id).where(Affiliate.code == code, Affiliate.status == "active")) is not None


async def get_or_create_referral_code(db: AsyncSession, customer_id: str) -> Referral:
    existing = await db.scalar(
        select(Referral).where(Referral.referrer_customer_id == customer_id, Referral.referred_customer_id.is_(None))
    )
    if existing:
        return existing

    code = generate_referral_code()
    referral = Referral(code=code, referrer_customer_id=customer_id, status="pending")
    db.add(referral)
    await db.commit()
    await db.refresh(referral)
    return referral


async def customer_codes_are_reusable(db: AsyncSession) -> bool:
    """Is the 'customers' own codes can bring in more than one friend' switch on? Off when the program's
    settings haven't been created yet - the original one-friend-per-code behaviour."""
    row = await db.get(AffiliateSettings, AFFILIATE_SETTINGS_ID)
    return bool(row and row.reusable_customer_codes)


async def _record_referral(db: AsyncSession, referrer_customer_id, customer_id: str, now: datetime) -> Referral:
    """One friend's own referral, with a code of its own so the shareable code can stay open. Every referral
    made through a reusable code (an affiliate's, or a customer's when the switch is on) is recorded this way,
    so each friend is credited, converted and rewarded separately."""
    row_code = generate_referral_code()
    while await db.scalar(select(Referral.id).where(Referral.code == row_code)):
        row_code = generate_referral_code()
    referral = Referral(
        code=row_code,
        referrer_customer_id=referrer_customer_id,
        referred_customer_id=customer_id,
        referred_at=now,
        status="pending",
    )
    db.add(referral)
    await db.commit()
    await db.refresh(referral)
    return referral


async def attribute_referrer(
    db: AsyncSession, code: str | None, customer_id: str, *, raise_on_self: bool = True
) -> Referral | None:
    """Links a customer to whoever referred them, using either kind of code:
    an ordinary customer's referral code (one friend only, unless management
    has switched on reusable customer codes), or an enrolled affiliate's
    reusable code. Used at registration AND when a guest asks for a quote (most
    customers never register), so referrers get credit either way.

    A customer can only ever be attributed once, and only before they have
    bought anything - referral is for NEW customers. Returns the Referral, or
    None when there is nothing to link (unknown code, already referred, an
    existing customer...). Never marks anything converted: conversion means a
    policy is issued (see mark_converted_if_referred)."""
    code = clean_code(code)
    if not code:
        return None
    customer_id = str(customer_id)

    if await db.scalar(select(Referral.id).where(Referral.referred_customer_id == customer_id).limit(1)):
        return None
    if await db.scalar(select(Policy.id).where(Policy.customer_id == customer_id).limit(1)):
        return None

    now = datetime.now(timezone.utc)

    referral = await db.scalar(
        select(Referral).where(Referral.code == code, Referral.status == "pending", Referral.referred_customer_id.is_(None))
    )
    if referral:
        if str(referral.referrer_customer_id) == customer_id:
            if raise_on_self:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "You cannot refer yourself")
            return None
        if await customer_codes_are_reusable(db):
            # Reusable: the customer's code stays open for the next friend, and this friend gets their own
            # referral - exactly how an affiliate's code works.
            return await _record_referral(db, referral.referrer_customer_id, customer_id, now)
        referral.referred_customer_id = customer_id
        referral.referred_at = now
        await db.commit()
        await db.refresh(referral)
        return referral

    affiliate = await db.scalar(select(Affiliate).where(Affiliate.code == code, Affiliate.status == "active"))
    if affiliate:
        if str(affiliate.customer_id) == customer_id:
            if raise_on_self:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "You cannot refer yourself")
            return None
        return await _record_referral(db, affiliate.customer_id, customer_id, now)
    return None


async def redeem_referral_code(db: AsyncSession, code: str, new_customer_id: str) -> Referral | None:
    """Links a new customer to the referral that brought them in (see
    attribute_referrer). Doesn't mark it 'converted' yet - conversion means the
    referred customer's first policy issues (mark_converted_if_referred, called
    from policy_service.issue_policy), not just registering."""
    return await attribute_referrer(db, code, new_customer_id, raise_on_self=True)


async def mark_converted_if_referred(db: AsyncSession, customer_id: str, policy_id: str) -> None:
    """Called when a policy is issued - if this customer arrived via a
    referral and this is their first policy, mark the referral converted.
    Reward payment itself is a manual admin action (spec §42: 'keep reward
    logic configurable'), not automated here."""
    referral = await db.scalar(
        select(Referral).where(Referral.referred_customer_id == customer_id, Referral.status == "pending")
    )
    if referral:
        referral.status = "converted"
        referral.policy_id = policy_id
        await db.commit()
