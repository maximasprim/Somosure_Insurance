"""An insurer that does not price a request online (it quotes that band on referral, or does not sell Third Party
Only on its own) simply sits out: the customer must not be told it was "temporarily unavailable". A genuine failure
still is. One test function on purpose - it drives the real /quotes endpoint, so it uses the application's own database
connection and is kept to a single event loop."""

from app.db.seed import seed_rate_cards


async def _ask(client, phone, **answers):
    res = await client.post(
        "/api/v1/quotes",
        json={"category": "motor", "answers": {"owner_phone": phone, "owner_name": "Decline Probe", "year": 2024, "make": "Toyota", "model": "Vitz", **answers}},
    )
    assert res.status_code == 200, res.text
    return res.json()


async def test_a_decline_is_not_a_failure_but_a_real_failure_still_is(client, db_session, monkeypatch):
    await seed_rate_cards(db_session)
    await db_session.commit()

    # Sanlam Allianz does not sell Third Party Only online, Heritage's corporate comprehensive is referred...
    tpo = await _ask(client, "0700000901", value=900000, usage="private", cover_type="third_party")
    names = [q["provider_name"] for q in tpo["quotes"]]
    assert any(n.startswith("Heritage") for n in names) and not any(n.startswith("Sanlam") for n in names)
    assert tpo["note"] is None  # ...and that is perfectly normal: no "temporarily unavailable" banner

    # a rare make is referred by Sanlam Allianz: again no banner, and the other insurers still quote
    rare = await _ask(client, "0700000902", value=9000000, usage="private", cover_type="comprehensive", make="Ferrari", model="488")
    assert rare["note"] is None
    assert not any(q["provider_name"].startswith("Sanlam") for q in rare["quotes"])

    # a genuine failure (not a pricing decision) is still reported
    from app.providers.rate_card_adapter import RateCardAdapter

    async def broken(self, product_category, answers):
        raise RuntimeError("the insurer's system fell over")

    monkeypatch.setattr(RateCardAdapter, "get_quotes_bulk", broken)
    failed = await _ask(client, "0700000903", value=900000, usage="private", cover_type="comprehensive")
    assert failed["note"] == "Some insurers were temporarily unavailable; showing available quotations."
