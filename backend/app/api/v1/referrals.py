from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.rate_limit import limiter
from app.services.referral_service import referral_code_is_usable

router = APIRouter(prefix="/api/v1/referrals", tags=["referrals"])


@router.get("/check")
@limiter.limit("30/minute")
async def check_referral_code(request: Request, code: str = Query("", max_length=40), db: AsyncSession = Depends(get_db)):
    """Lets the quote and sign-up pages tell a customer straight away whether the referral code they typed will
    be credited, instead of silently ignoring a typo. Public (visitors aren't signed in yet) and rate-limited so
    it can't be used to guess codes. It answers yes or no only - never who the code belongs to.

    The check uses the same rules as the real attribution (see referral_service.attribute_referrer), so a code
    that passes here is credited the same way as one that arrived through a referral link."""
    return {"valid": await referral_code_is_usable(db, code)}
