"""rate cards: per-tonne pricing, tonnage-banded excess, and corrections to CIC's loaded card

Schema (all nullable, so every existing row and every existing quote prices exactly as before):
  * rate_card_tiers.per_unit_amount / per_unit_above  - "25,000 + 500 for every additional tonne over 30"
  * rate_card_excesses.min_tonnes / max_tonnes        - an excess that depends on the vehicle's size

Data: the seed routine never overwrites rows that already exist (so an admin's edits are safe), which also means
corrections to the seed never reach a database that was seeded earlier. This applies the audit of CIC's two rate
cards (effective 1 July 2026) to a live database, and touches ONLY rows that still hold the original seeded
values - anything an admin has since edited is left alone:
  * Motor Private: adds the Political Violence extension (0.25% of sum insured, min Kshs 2,500) the card lists.
  * Institutional vehicles: the card gives no minimum premium; the Kshs 50,000 floor was not sourced -> removed.
  * General cartage over 30 tonnes: Kshs 25,000 + Kshs 500 per additional tonne is now priced, not just noted.
  * "Third Party Bodily Injuries - Nil" excess added to the private, corporate, own-goods and cartage schedules.
  * General cartage third-party property damage excess banded by size (up to / over 20 tonnes).
  * Prime mover (listed under General Cartage on the card) gets General Cartage's excess schedule.
  * Adds CIC's two private fleet classes, which the card prices and the quote form already offers: individual
    fleet (comprehensive as a single unit, Third Party Kshs 6,500) and corporate fleet (as corporate).

Nothing is applied where CIC has not been seeded yet - a fresh install gets the corrected data from the seed.

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-16
"""

import uuid

import sqlalchemy as sa
from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None

CIC_NAME = "CIC General Insurance Ltd"
OLD_CARTAGE_NOTE = "(base figure priced below; the per-tonne addition is not applied automatically)"
NEW_CARTAGE_NOTE = "(applied automatically from the vehicle's tonnage; each started tonne over 30 counts)"
NIL_BI_LABEL = "Third Party Bodily Injuries - Nil"


def upgrade() -> None:
    op.add_column("rate_card_tiers", sa.Column("per_unit_amount", sa.Numeric(14, 2), nullable=True))
    op.add_column("rate_card_tiers", sa.Column("per_unit_above", sa.Numeric(14, 2), nullable=True))
    op.add_column("rate_card_excesses", sa.Column("min_tonnes", sa.Numeric(8, 2), nullable=True))
    op.add_column("rate_card_excesses", sa.Column("max_tonnes", sa.Numeric(8, 2), nullable=True))
    _correct_cic(op.get_bind())


def downgrade() -> None:
    # The data corrections are not reversed: they only ever made CIC's rows match CIC's own published card.
    op.drop_column("rate_card_excesses", "max_tonnes")
    op.drop_column("rate_card_excesses", "min_tonnes")
    op.drop_column("rate_card_tiers", "per_unit_above")
    op.drop_column("rate_card_tiers", "per_unit_amount")


def _clone_rows(conn, table: str, old_class, new_class) -> None:
    """Copy every row of `table` that belongs to a vehicle class onto another class (new ids, all other columns
    as they are). Column names are read from the database, so this stays correct if a column is added later."""
    columns = [
        r[0]
        for r in conn.execute(
            sa.text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = :t "
                "AND column_name NOT IN ('id', 'vehicle_class_id') ORDER BY ordinal_position"
            ),
            {"t": table},
        )
    ]
    listed = ", ".join(columns)
    marks = ", ".join(f":{c}" for c in columns)
    for row in conn.execute(sa.text(f"SELECT {listed} FROM {table} WHERE vehicle_class_id = :c"), {"c": old_class}).mappings().all():
        conn.execute(
            sa.text(f"INSERT INTO {table} (id, vehicle_class_id, {listed}) VALUES (:__id, :__class, {marks})"),
            {**dict(row), "__id": uuid.uuid4(), "__class": new_class},
        )


def _clone_class(conn, provider_id, classes: dict, source_code: str, new_code: str, new_label: str, notes: str) -> object | None:
    """A new vehicle class that starts as an exact copy of an existing one (rates, excesses, extensions, free
    benefits). Does nothing if the source is missing or the new class already exists."""
    source = classes.get(source_code)
    if source is None or new_code in classes:
        return None
    columns = [
        r[0]
        for r in conn.execute(
            sa.text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'rate_card_vehicle_classes' "
                "AND column_name NOT IN ('id', 'code', 'label', 'notes') ORDER BY ordinal_position"
            )
        )
    ]
    listed = ", ".join(columns)
    row = conn.execute(sa.text(f"SELECT {listed} FROM rate_card_vehicle_classes WHERE id = :c"), {"c": source}).mappings().one()
    new_id = uuid.uuid4()
    marks = ", ".join(f":{c}" for c in columns)
    conn.execute(
        sa.text(f"INSERT INTO rate_card_vehicle_classes (id, code, label, notes, {listed}) VALUES (:__id, :__code, :__label, :__notes, {marks})"),
        {**dict(row), "__id": new_id, "__code": new_code, "__label": new_label, "__notes": notes},
    )
    for table in ("rate_card_tiers", "rate_card_excesses", "rate_card_extensions", "rate_card_free_benefits"):
        _clone_rows(conn, table, source, new_id)
    classes[new_code] = new_id
    return new_id


def _correct_cic(conn) -> None:
    provider_id = conn.execute(sa.text("SELECT id FROM insurance_providers WHERE name = :n"), {"n": CIC_NAME}).scalar()
    if provider_id is None:
        return  # CIC not seeded here yet - the seed will create it with the corrected data

    classes = {
        row.code: row.id
        for row in conn.execute(
            sa.text("SELECT id, code FROM rate_card_vehicle_classes WHERE provider_id = :p"), {"p": provider_id}
        )
    }

    # 1. Political Violence on Motor Private (individual)
    private = classes.get("motor_private")
    if private is not None and not conn.execute(
        sa.text("SELECT 1 FROM rate_card_extensions WHERE vehicle_class_id = :c AND code = 'political_violence'"),
        {"c": private},
    ).first():
        conn.execute(
            sa.text(
                "INSERT INTO rate_card_extensions (id, provider_id, vehicle_class_id, code, label, basis, rate_percent, min_amount) "
                "VALUES (:id, :p, :c, 'political_violence', 'Political violence and terrorism', "
                "'percent_of_sum_insured', 0.25, 2500)"
            ),
            {"id": uuid.uuid4(), "p": provider_id, "c": private},
        )

    # 2. Institutional vehicles: no minimum premium on the card (only if still the seeded 50,000)
    institutional = classes.get("motor_commercial_institutional")
    if institutional is not None:
        conn.execute(
            sa.text(
                "UPDATE rate_card_tiers SET min_premium = NULL, "
                "label = 'Flat rate, before performance-based loading (CIC states no minimum premium for this row)' "
                "WHERE vehicle_class_id = :c AND cover_type = 'comprehensive' AND min_premium = 50000"
            ),
            {"c": institutional},
        )

    # 3. General cartage over 30 tonnes: 25,000 + 500 per additional tonne (only the untouched seeded tier)
    cartage = classes.get("motor_commercial_general_cartage")
    if cartage is not None:
        conn.execute(
            sa.text(
                "UPDATE rate_card_tiers SET per_unit_amount = 500, per_unit_above = 30, "
                "label = 'Over 30 tonnes: Kshs. 25,000 plus Kshs. 500 for every additional tonne over 30' "
                "WHERE vehicle_class_id = :c AND cover_type = 'tpo' AND band_unit = 'tonnes' "
                "AND min_value = 30.01 AND flat_amount = 25000 AND per_unit_amount IS NULL"
            ),
            {"c": cartage},
        )
        note = conn.execute(sa.text("SELECT notes FROM rate_card_vehicle_classes WHERE id = :c"), {"c": cartage}).scalar()
        if note and OLD_CARTAGE_NOTE in note:
            conn.execute(
                sa.text("UPDATE rate_card_vehicle_classes SET notes = :n WHERE id = :c"),
                {"n": note.replace(OLD_CARTAGE_NOTE, NEW_CARTAGE_NOTE), "c": cartage},
            )

    # 4. Third Party Bodily Injuries - Nil, on every CIC schedule that lists it
    for code in ("motor_private", "motor_private_corporate", "motor_commercial_own_goods", "motor_commercial_general_cartage"):
        class_id = classes.get(code)
        if class_id is None:
            continue
        if not conn.execute(
            sa.text("SELECT 1 FROM rate_card_excesses WHERE vehicle_class_id = :c AND peril = 'third_party_bodily_injury'"),
            {"c": class_id},
        ).first():
            conn.execute(
                sa.text(
                    "INSERT INTO rate_card_excesses (id, provider_id, vehicle_class_id, peril, basis, flat_amount, label) "
                    "VALUES (:id, :p, :c, 'third_party_bodily_injury', 'flat', 0, :label)"
                ),
                {"id": uuid.uuid4(), "p": provider_id, "c": class_id, "label": NIL_BI_LABEL},
            )

    # 5. General cartage third-party property damage excess, banded by size
    if cartage is not None:
        conn.execute(
            sa.text(
                "UPDATE rate_card_excesses SET max_tonnes = 20 WHERE vehicle_class_id = :c AND peril = 'third_party_property_damage' "
                "AND flat_amount = 20000 AND min_tonnes IS NULL AND max_tonnes IS NULL"
            ),
            {"c": cartage},
        )
        conn.execute(
            sa.text(
                "UPDATE rate_card_excesses SET min_tonnes = 20 WHERE vehicle_class_id = :c AND peril = 'third_party_property_damage' "
                "AND flat_amount = 30000 AND min_tonnes IS NULL AND max_tonnes IS NULL"
            ),
            {"c": cartage},
        )

    # 6. Prime mover: General Cartage's excess schedule (only if it has none of its own)
    prime = classes.get("motor_commercial_prime_mover")
    if prime is not None and cartage is not None:
        has_own = conn.execute(
            sa.text("SELECT 1 FROM rate_card_excesses WHERE vehicle_class_id = :c LIMIT 1"), {"c": prime}
        ).first()
        if not has_own:
            for row in conn.execute(
                sa.text(
                    "SELECT peril, basis, rate_percent, flat_amount, min_amount, label, min_tonnes, max_tonnes "
                    "FROM rate_card_excesses WHERE vehicle_class_id = :c"
                ),
                {"c": cartage},
            ).fetchall():
                conn.execute(
                    sa.text(
                        "INSERT INTO rate_card_excesses (id, provider_id, vehicle_class_id, peril, basis, rate_percent, "
                        "flat_amount, min_amount, label, min_tonnes, max_tonnes) VALUES (:id, :p, :c, :peril, :basis, "
                        ":rate, :flat, :minimum, :label, :lo, :hi)"
                    ),
                    {
                        "id": uuid.uuid4(), "p": provider_id, "c": prime, "peril": row.peril, "basis": row.basis,
                        "rate": row.rate_percent, "flat": row.flat_amount, "minimum": row.min_amount,
                        "label": row.label, "lo": row.min_tonnes, "hi": row.max_tonnes,
                    },
                )

    # 7. Private fleet classes (the card prices them; the quote form offers them)
    fleet_individual = _clone_class(
        conn, provider_id, classes, "motor_private", "motor_private_fleet_individual",
        "Motor Private - Individual fleet (3 or more vehicles)",
        "Three or more vehicles registered under one name (Note 1). Comprehensive uses the same value bands as a single "
        "unit (minimum premium Kshs. 37,500); the Third Party fleet rate is Kshs. 6,500 flat per unit instead of 7,500.",
    )
    if fleet_individual is not None:
        conn.execute(
            sa.text(
                "UPDATE rate_card_tiers SET flat_amount = 6500, min_premium = 6500, label = 'Third Party Fleet Rate (3 or more units)' "
                "WHERE vehicle_class_id = :c AND cover_type = 'tpo'"
            ),
            {"c": fleet_individual},
        )
    _clone_class(
        conn, provider_id, classes, "motor_private_corporate", "motor_private_fleet_corporate",
        "Motor Private - Corporate fleet",
        "CIC prices corporate fleet and non-fleet business identically (comprehensive 4%, Third Party Kshs. 6,500).",
    )
