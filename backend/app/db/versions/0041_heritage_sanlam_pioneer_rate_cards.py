"""rate cards: Heritage, Sanlam Allianz and Pioneer's updated card

Schema (every new column is nullable or defaults to the old behaviour, so all existing rows and quotes price
exactly as before):
  * rate_card_tiers.risk_group / refer              - make/model-group rates; "on referral" bands
  * rate_card_extensions.min/max_sum_insured, included, disabled
                                                    - prices that change with the vehicle's value; benefits
                                                      included in the premium; benefits a class does not offer
  * rate_card_free_benefits.min/max_sum_insured     - included benefits that change with value (Standard/Premier)
  * rate_card_vehicle_classes.psv_types             - which PSV types a class prices
  * rate_card_vehicle_groups (new table)            - "high risk models", "Probox and similar", "rare models"

Data (from app/db/rate_card_seed_data_2026.py, using plain SQL with explicit columns so later schema changes cannot
break this migration). Everything is insert-if-missing: nothing an admin has edited is overwritten.
  * Adds Heritage Insurance Company Kenya Ltd and Sanlam Allianz General Insurance (K) Ltd with all their classes.
  * Pioneer: per-class included / charged / not-offered benefits from its updated card, the second courtesy-car
    option, the canonical Own Goods and General Cartage classes (cloned from its hybrid class, so Pioneer is quoted
    for ordinary commercial vehicles), and online-platform-only taxis. Classes whose card is internally ambiguous
    are marked needs_review.

downgrade() removes the new insurers' rate rows (keeping just their provider records, deactivated, since quotes
may reference them) and the Pioneer rows that only make sense with the new columns, then drops the columns. Running
the upgrade again rebuilds everything from the data module and reactivates a provider that has no classes.

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-17
"""

import json
import uuid

import sqlalchemy as sa
from alembic import op

from app.db import rate_card_seed_data_2026 as data

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None

JSON_COLUMNS = {"makes", "models", "psv_types", "payment_plans"}


def upgrade() -> None:
    op.add_column("rate_card_tiers", sa.Column("risk_group", sa.String(40), nullable=True))
    op.add_column("rate_card_tiers", sa.Column("refer", sa.Boolean(), nullable=False, server_default=sa.false()))
    for column in ("min_sum_insured", "max_sum_insured"):
        op.add_column("rate_card_extensions", sa.Column(column, sa.Numeric(14, 2), nullable=True))
        op.add_column("rate_card_free_benefits", sa.Column(column, sa.Numeric(14, 2), nullable=True))
    op.add_column("rate_card_extensions", sa.Column("included", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("rate_card_extensions", sa.Column("disabled", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("rate_card_vehicle_classes", sa.Column("psv_types", sa.JSON(), nullable=True))
    op.create_table(
        "rate_card_vehicle_groups",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("provider_id", sa.UUID(), sa.ForeignKey("insurance_providers.id"), nullable=False),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("label", sa.String(150), nullable=False),
        sa.Column("makes", sa.JSON(), nullable=True),
        sa.Column("models", sa.JSON(), nullable=True),
        sa.Column("max_vehicle_age_years", sa.Integer(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.UniqueConstraint("provider_id", "code", name="uq_rate_card_group_provider_code"),
    )

    conn = op.get_bind()
    _add_new_insurers(conn)
    _correct_pioneer(conn)


def downgrade() -> None:
    conn = op.get_bind()
    for provider_def in data.PROVIDERS_2026:
        new_id = _provider_id(conn, provider_def["name"])
        if new_id is None:
            continue
        for table in ("rate_card_tiers", "rate_card_excesses", "rate_card_extensions", "rate_card_free_benefits"):
            conn.execute(
                sa.text(f"DELETE FROM {table} WHERE vehicle_class_id IN "
                        "(SELECT id FROM rate_card_vehicle_classes WHERE provider_id = :p)"),
                {"p": new_id},
            )
        conn.execute(sa.text("DELETE FROM rate_card_extensions WHERE provider_id = :p"), {"p": new_id})
        conn.execute(sa.text("DELETE FROM rate_card_free_benefits WHERE provider_id = :p"), {"p": new_id})
        conn.execute(sa.text("DELETE FROM rate_card_vehicle_classes WHERE provider_id = :p"), {"p": new_id})
        conn.execute(sa.text("UPDATE insurance_providers SET status = 'inactive' WHERE id = :p"), {"p": new_id})
    pioneer = conn.execute(sa.text("SELECT id FROM insurance_providers WHERE name = :n"), {"n": data.PIONEER_PROVIDER_NAME}).scalar()
    if pioneer is not None:
        for code, _label in data.PIONEER_HYBRID_CLONES:
            clone = conn.execute(
                sa.text("SELECT id FROM rate_card_vehicle_classes WHERE provider_id = :p AND code = :c"), {"p": pioneer, "c": code}
            ).scalar()
            if clone is not None:
                for table in ("rate_card_tiers", "rate_card_excesses", "rate_card_extensions", "rate_card_free_benefits"):
                    conn.execute(sa.text(f"DELETE FROM {table} WHERE vehicle_class_id = :c"), {"c": clone})
                conn.execute(sa.text("DELETE FROM rate_card_vehicle_classes WHERE id = :c"), {"c": clone})
        # class-scoped rows that rely on the new columns would behave as duplicates without them
        conn.execute(
            sa.text(
                "DELETE FROM rate_card_extensions WHERE provider_id = :p AND vehicle_class_id IS NOT NULL "
                "AND (included OR disabled OR min_sum_insured IS NOT NULL OR max_sum_insured IS NOT NULL)"
            ),
            {"p": pioneer},
        )
        conn.execute(sa.text("DELETE FROM rate_card_extensions WHERE provider_id = :p AND code = 'courtesy_car_20_days'"), {"p": pioneer})
    op.drop_table("rate_card_vehicle_groups")
    op.drop_column("rate_card_vehicle_classes", "psv_types")
    op.drop_column("rate_card_extensions", "disabled")
    op.drop_column("rate_card_extensions", "included")
    for column in ("max_sum_insured", "min_sum_insured"):
        op.drop_column("rate_card_free_benefits", column)
        op.drop_column("rate_card_extensions", column)
    op.drop_column("rate_card_tiers", "refer")
    op.drop_column("rate_card_tiers", "risk_group")


# ------------------------------------------------------------------------------------------- helpers


def _insert(conn, table: str, values: dict) -> None:
    columns = list(values)
    binds = ", ".join(f"CAST(:{c} AS JSON)" if c in JSON_COLUMNS else f":{c}" for c in columns)
    params = {c: (json.dumps(v) if c in JSON_COLUMNS and v is not None else v) for c, v in values.items()}
    conn.execute(sa.text(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({binds})"), params)


def _provider_id(conn, name: str):
    return conn.execute(sa.text("SELECT id FROM insurance_providers WHERE name = :n"), {"n": name}).scalar()


def _add_class(conn, provider_id, class_def: dict, default_source: str) -> None:
    class_id = uuid.uuid4()
    _insert(conn, "rate_card_vehicle_classes", {
        "id": class_id, "provider_id": provider_id, "product_category": "motor", "code": class_def["code"],
        "label": class_def["label"], "min_sum_insured": class_def.get("min_sum_insured"),
        "max_vehicle_age_years": class_def.get("max_vehicle_age_years"),
        "comprehensive_ineligible_action": class_def.get("comprehensive_ineligible_action", "downgrade_to_tpo"),
        "psv_types": class_def.get("psv_types"), "source_document": class_def.get("source_document", default_source),
        "data_confidence": class_def.get("data_confidence", "verified"), "notes": class_def.get("notes"), "is_active": True,
    })
    for tier in class_def["tiers"]:
        _insert(conn, "rate_card_tiers", {"id": uuid.uuid4(), "vehicle_class_id": class_id, "band_unit": "sum_insured",
                                          "refer": False, "tier_order": 0, **tier})
    for excess in class_def.get("excesses", []):
        _insert(conn, "rate_card_excesses", {"id": uuid.uuid4(), "provider_id": provider_id, "vehicle_class_id": class_id,
                                             "basis": "percent_of_sum_insured", **excess})
    for ext in class_def.get("extensions", []):
        _insert(conn, "rate_card_extensions", {"id": uuid.uuid4(), "provider_id": provider_id, "vehicle_class_id": class_id,
                                               "basis": "percent_of_sum_insured", "included": False, "disabled": False, **ext})
    for benefit in class_def.get("free_benefits", []):
        _insert(conn, "rate_card_free_benefits", {"id": uuid.uuid4(), "provider_id": provider_id, "vehicle_class_id": class_id,
                                                  "cover_type": "comprehensive", "is_active": True, **benefit})


def _add_new_insurers(conn) -> None:
    plans = {
        data.PROVIDERS_2026[0]["name"]: (data.HERITAGE_SOURCE_PRIVATE, data.HERITAGE_CLASSES, data.HERITAGE_GROUPS),
        data.PROVIDERS_2026[1]["name"]: (data.SANLAM_SOURCE, data.SANLAM_CLASSES, data.SANLAM_GROUPS),
    }
    for provider_def in data.PROVIDERS_2026:
        name = provider_def["name"]
        provider_id = _provider_id(conn, name)
        if provider_id is None:
            provider_id = uuid.uuid4()
            _insert(conn, "insurance_providers", {
                "id": provider_id, "name": name, "provider_type": provider_def["provider_type"],
                "integration_mode": "rate_card", "supports_quote": True, "supports_policy": False,
                "supports_payment": False, "supports_documents": False, "supports_claims": False,
                "supports_renewal": False, "supports_webhooks": False, "status": "active",
                "integration_version": "rate-card-1.0", "payment_plans": {},
            })
        source, classes, groups = plans[name]
        if not conn.execute(sa.text("SELECT 1 FROM rate_card_vehicle_classes WHERE provider_id = :p LIMIT 1"), {"p": provider_id}).first():
            # a brand-new provider, or one whose rows were removed by a downgrade: (re)activate it
            conn.execute(sa.text("UPDATE insurance_providers SET status = 'active' WHERE id = :p"), {"p": provider_id})
        for group in groups:
            if not conn.execute(
                sa.text("SELECT 1 FROM rate_card_vehicle_groups WHERE provider_id = :p AND code = :c"),
                {"p": provider_id, "c": group["code"]},
            ).first():
                _insert(conn, "rate_card_vehicle_groups", {"id": uuid.uuid4(), "provider_id": provider_id, **group})
        for class_def in classes:
            if conn.execute(
                sa.text("SELECT 1 FROM rate_card_vehicle_classes WHERE provider_id = :p AND code = :c"),
                {"p": provider_id, "c": class_def["code"]},
            ).first():
                continue  # never clobber an existing class
            _add_class(conn, provider_id, class_def, source)


def _clone_rows(conn, table: str, old_class, new_class) -> None:
    columns = [
        r[0] for r in conn.execute(
            sa.text("SELECT column_name FROM information_schema.columns WHERE table_name = :t "
                    "AND column_name NOT IN ('id', 'vehicle_class_id') ORDER BY ordinal_position"), {"t": table})
    ]
    listed = ", ".join(columns)
    marks = ", ".join(f":{c}" for c in columns)
    for row in conn.execute(sa.text(f"SELECT {listed} FROM {table} WHERE vehicle_class_id = :c"), {"c": old_class}).mappings().all():
        conn.execute(
            sa.text(f"INSERT INTO {table} (id, vehicle_class_id, {listed}) VALUES (:__id, :__class, {marks})"),
            {**dict(row), "__id": uuid.uuid4(), "__class": new_class},
        )


def _clone_class(conn, source_class, new_code: str, new_label: str, provider_id) -> None:
    columns = [
        r[0] for r in conn.execute(
            sa.text("SELECT column_name FROM information_schema.columns WHERE table_name = 'rate_card_vehicle_classes' "
                    "AND column_name NOT IN ('id', 'code', 'label', 'psv_types') ORDER BY ordinal_position"))
    ]
    listed = ", ".join(columns)
    marks = ", ".join(f":{c}" for c in columns)
    row = conn.execute(sa.text(f"SELECT {listed} FROM rate_card_vehicle_classes WHERE id = :c"), {"c": source_class}).mappings().one()
    new_id = uuid.uuid4()
    conn.execute(
        sa.text(f"INSERT INTO rate_card_vehicle_classes (id, code, label, {listed}) VALUES (:__id, :__code, :__label, {marks})"),
        {**dict(row), "__id": new_id, "__code": new_code, "__label": new_label},
    )
    for table in ("rate_card_tiers", "rate_card_excesses", "rate_card_extensions", "rate_card_free_benefits"):
        _clone_rows(conn, table, source_class, new_id)


def _correct_pioneer(conn) -> None:
    provider_id = _provider_id(conn, data.PIONEER_PROVIDER_NAME)
    if provider_id is None:
        return  # Pioneer not seeded here yet - the seed will create it with the updated card

    classes = {
        r.code: r.id for r in conn.execute(
            sa.text("SELECT id, code FROM rate_card_vehicle_classes WHERE provider_id = :p"), {"p": provider_id})
    }

    # 1. provider-wide: the card's second courtesy-car option
    for ext in data.PIONEER_NEW_PROVIDER_EXTENSIONS:
        if not conn.execute(
            sa.text("SELECT 1 FROM rate_card_extensions WHERE provider_id = :p AND vehicle_class_id IS NULL AND code = :c"),
            {"p": provider_id, "c": ext["code"]},
        ).first():
            _insert(conn, "rate_card_extensions", {"id": uuid.uuid4(), "provider_id": provider_id, "vehicle_class_id": None,
                                                   "basis": "percent_of_sum_insured", "included": False, "disabled": False, **ext})

    # 2. per-class included / charged / not-offered benefits - only for codes the class has no row for
    for class_code, rows in data.PIONEER_CLASS_EXTENSIONS.items():
        class_id = classes.get(class_code)
        if class_id is None:
            continue
        present = {
            r[0] for r in conn.execute(sa.text("SELECT code FROM rate_card_extensions WHERE vehicle_class_id = :c"), {"c": class_id})
        }
        for ext in rows:
            if ext["code"] in present:
                continue
            _insert(conn, "rate_card_extensions", {"id": uuid.uuid4(), "provider_id": provider_id, "vehicle_class_id": class_id,
                                                   "basis": "percent_of_sum_insured", "included": False, "disabled": False, **ext})

    # 3. classes whose card is internally ambiguous are flagged for confirmation
    for class_code, note in data.PIONEER_NEEDS_REVIEW.items():
        class_id = classes.get(class_code)
        if class_id is None:
            continue
        current = conn.execute(sa.text("SELECT notes FROM rate_card_vehicle_classes WHERE id = :c"), {"c": class_id}).scalar() or ""
        conn.execute(
            sa.text("UPDATE rate_card_vehicle_classes SET data_confidence = 'needs_review', notes = :n WHERE id = :c"),
            {"n": current if note in current else f"{current} {note}".strip(), "c": class_id},
        )

    # 4. the card's UBER row is online-platform taxis only
    taxi = classes.get("psv_taxi")
    if taxi is not None:
        conn.execute(
            sa.text("UPDATE rate_card_vehicle_classes SET psv_types = CAST(:t AS JSON) WHERE id = :c AND psv_types IS NULL"),
            {"t": json.dumps(data.PIONEER_PSV_TAXI_TYPES), "c": taxi},
        )

    # 5. the canonical Own Goods / General Cartage classes the quote form selects, cloned from the hybrid class
    hybrid = classes.get("motor_commercial_hybrid")
    if hybrid is not None:
        for code, label in data.PIONEER_HYBRID_CLONES:
            if code not in classes:
                _clone_class(conn, hybrid, code, label, provider_id)
