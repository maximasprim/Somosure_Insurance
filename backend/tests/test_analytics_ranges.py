"""Dashboard reporting periods (7/30/90 days, 1-5 years) and the agency headline figures.

The pure bucketing tests need no database; the API tests use the same helpers as test_sales_sync_api.py.
"""

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.services.analytics_buckets import ALLOWED_RANGES, bucket_dates, bucket_unit
from tests.test_sales_import_api import _admin, _auth
from tests.test_sales_sync_api import _seed_policy

ANALYTICS = "/api/v1/admin/reports/analytics"


def test_periods_are_days_then_one_to_five_years():
    assert ALLOWED_RANGES == (7, 30, 90, 365, 730, 1095, 1460, 1825)
    # the periods that were there before are all still there
    assert {7, 30, 90, 365} <= set(ALLOWED_RANGES)


def test_every_year_period_is_bucketed_by_month_and_stays_small():
    today = date(2026, 12, 14)
    for days in (365, 730, 1095, 1460, 1825):
        assert bucket_unit(days) == "month"
        points = bucket_dates(today - timedelta(days=days), today, "month")
        assert len(points) <= 62  # five years is about 60 points, never hundreds
    assert bucket_unit(7) == "day" and bucket_unit(30) == "day" and bucket_unit(90) == "week"


@pytest.mark.parametrize("days", [7, 30, 90, 365, 730, 1095, 1460, 1825])
async def test_every_period_is_accepted(client, db_session, days):
    token = await _admin(client, db_session)
    res = await client.get(f"{ANALYTICS}?days={days}", headers=_auth(token))
    assert res.status_code == 200
    body = res.json()
    assert body["range_days"] == days
    assert body["unavailable"] == []


async def test_other_periods_are_still_refused(client, db_session):
    token = await _admin(client, db_session)
    for days in (0, 1, 45, 366, 1826, 3650):
        assert (await client.get(f"{ANALYTICS}?days={days}", headers=_auth(token))).status_code == 422


async def test_headline_figures_for_an_agency(client, db_session, seeded_providers):
    """Revenue = commission; gross premium = money collected from customers; the old keys keep their meaning."""
    from app.models.payment import Payment
    from app.models.policy import Policy

    token = await _admin(client, db_session)
    customer, with_commission = await _seed_policy(db_session, seeded_providers[0], "AG-1", "20000", name="Agency Buyer")
    _, without_commission = await _seed_policy(db_session, seeded_providers[0], "AG-2", "30000", phone="0711000444", name="No Commission")
    with_commission.commission = Decimal("2000")
    db_session.add(
        Payment(
            reference=f"PAY-{uuid.uuid4().hex[:8].upper()}", customer_id=customer.id, policy_id=with_commission.id,
            amount=Decimal("20000"), method="mpesa", status="successful",
        )
    )
    # a failed payment must not count as collected
    db_session.add(
        Payment(
            reference=f"PAY-{uuid.uuid4().hex[:8].upper()}", customer_id=customer.id, policy_id=without_commission.id,
            amount=Decimal("30000"), method="mpesa", status="failed",
        )
    )
    await db_session.commit()

    body = (await client.get(f"{ANALYTICS}?days=365", headers=_auth(token))).json()
    k = body["kpis"]
    assert k["commission"]["value"] == 2000  # the dashboard's "Revenue collected"
    assert k["gross_premium_collected"]["value"] == 20000  # successful payments only
    assert k["revenue"]["value"] == k["gross_premium_collected"]["value"]  # old key unchanged
    assert k["premium_written"]["value"] == 50000  # old key unchanged
    # 2,000 on the 20,000 premium that carries a commission = 10%; the policy with no commission is left out of the rate
    assert k["commission_rate"]["value"] == 10.0
    assert "change_pts" in k["commission_rate"]
    for key in ("policies_issued", "quote_requests", "applications", "new_customers", "conversion_pct"):
        assert key in k

    assert all("commission" in point for point in body["trend"])
    assert sum(point["commission"] for point in body["trend"]) == 2000
    assert sum(point["revenue"] for point in body["trend"]) == 20000
    assert sum(point["premium"] for point in body["trend"]) == 50000

    # a longer period still includes the same recent sales
    five = (await client.get(f"{ANALYTICS}?days=1825", headers=_auth(token))).json()
    assert five["kpis"]["commission"]["value"] == 2000
    assert five["bucket"] == "month"


async def test_commission_rate_is_zero_when_nothing_carries_a_commission(client, db_session, seeded_providers):
    token = await _admin(client, db_session)
    await _seed_policy(db_session, seeded_providers[0], "AG-3", "10000")
    k = (await client.get(f"{ANALYTICS}?days=30", headers=_auth(token))).json()["kpis"]
    assert k["commission"]["value"] == 0
    assert k["commission_rate"]["value"] == 0.0
