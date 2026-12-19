"""Rate cards added in December 2026: Heritage Insurance (private and commercial), Sanlam Allianz General
Insurance (K) Ltd (Revised Motor Insurance Rates 2026), and corrections to Pioneer Insurance Kenya from its updated
rating card. Same shapes as app/db/rate_card_seed_data.py, which this module only adds to; it imports nothing from it,
so the migration that loads this data into live databases (0041) can use it without pulling in the app.

Reading conventions used throughout (see docs/RATE_CARDS.md):

* A value band is written `min_value`..`max_value`, both inclusive, in steps of 0.01 (e.g. "above KES 1M" is
  1,000,000.01) so bands never overlap.
* `risk_group` ties a tier to a make/model group (see the *_GROUPS lists); a vehicle in the group uses the group's
  tiers where one covers its value, otherwise the ungrouped tiers.
* `refer=True` is a band the insurer takes "on referral": no online price is given. It is how the cards' "refer to
  underwriting" lines are represented, rather than guessing a number.
* An extension row with `included=True` is part of the premium ("x% inclusive of excess protector and PVT"); with
  `disabled=True` on a class it means the card does not offer it there.
* Anything the engine cannot apply (fleet rates, renewal loadings, discounts) is written into the class notes.
"""

import copy

# ----------------------------------------------------------------------------- providers

PROVIDERS_2026 = [
    {"key": "heritage insurance company kenya", "name": "Heritage Insurance Company Kenya Ltd", "provider_type": "insurer"},
    {"key": "sanlam allianz", "name": "Sanlam Allianz General Insurance (K) Ltd", "provider_type": "insurer"},
]

HERITAGE_SOURCE_PRIVATE = (
    "Heritage Insurance Company Kenya Ltd - 'Private Vehicles - HICK' rating card (Heritage_private_rates.pdf), "
    "individual vehicles; corporate clients are referred to Heritage HQ."
)
HERITAGE_SOURCE_COMMERCIAL = (
    "The Heritage Insurance Company Kenya Ltd - Motor Commercial Terms (Heritage_commercial_rates.pdf): "
    "comprehensive basic rates and Third Party Only premiums."
)
SANLAM_SOURCE = (
    "Sanlam Allianz General Insurance (K) Ltd - Revised Motor Insurance Rates 2026 "
    "(Revised_Motor_Pricing_Guidelines_2026.pdf): Standard Auto matrix, Premier Auto, Motor Commercial and "
    "Online Cabs. Rates apply to new business."
)


# ----------------------------------------------------------------------------- small builders


def _comp(rate, min_premium, lo, hi, label, order, unit="sum_insured", group=None):
    return {"cover_type": "comprehensive", "band_unit": unit, "min_value": lo, "max_value": hi, "rate_percent": rate,
            "min_premium": min_premium, "label": label, "tier_order": order, **({"risk_group": group} if group else {})}


def _tpo(amount, label, order, lo=None, hi=None, unit="none"):
    return {"cover_type": "tpo", "band_unit": unit, "min_value": lo, "max_value": hi, "flat_amount": amount,
            "min_premium": amount, "label": label, "tier_order": order}


def _refer(cover, label, order, lo=None, hi=None, unit="sum_insured", group=None):
    return {"cover_type": cover, "band_unit": unit, "min_value": lo, "max_value": hi, "refer": True,
            "label": label, "tier_order": order, **({"risk_group": group} if group else {})}


def _flat_excess(peril, amount, label, **band):
    return {"peril": peril, "basis": "flat", "flat_amount": amount, "label": label, **band}


def _pct_excess(peril, rate, minimum, label):
    return {"peril": peril, "basis": "percent_of_sum_insured", "rate_percent": rate, "min_amount": minimum, "label": label}


def _ext(code, label, rate=None, minimum=None, flat=None, basis=None, **extra):
    basis = basis or ("percent_of_sum_insured" if rate is not None else "flat")
    return {"code": code, "label": label, "basis": basis, "rate_percent": rate, "min_amount": minimum,
            "flat_amount": flat, **extra}


def _free(code, label, limit_amount=None, limit_label=None, **extra):
    return {"code": code, "label": label, "limit_amount": limit_amount, "limit_label": limit_label,
            "cover_type": "comprehensive", **extra}


# ----------------------------------------------------------------------------- HERITAGE
# Private (individual vehicles). Rated by sum insured; above KES 1M the rate depends on the make/model group.

_HERITAGE_HIGH_RISK = {
    "code": "high_risk",
    "label": "High risk models",
    "makes": ["subaru", "nissan", "honda", "mazda", "volkswagen", "bmw", "ford"],
    "models": [f"toyota|{m}" for m in
               ("probox", "allion", "wish", "rush", "noah", "axio", "fielder", "premio", "corolla", "voxy", "auris", "mark x")],
    "notes": "Heritage: all Subaru, Nissan, Honda, Mazda, Volkswagen, BMW and Ford models; Toyota Probox, Allion, "
             "Wish, Rush, Noah, Axio, Fielder, Premio, Corolla, Voxy, Auris and Mark X.",
}
_HERITAGE_RARE = {
    "code": "rare",
    "label": "Rare models (Porsche)",
    "makes": ["porsche"],
    "models": [],
    "notes": "Heritage lists Porsche as its rare-model category.",
}

HERITAGE_GROUPS = [_HERITAGE_HIGH_RISK, _HERITAGE_RARE]

_HERITAGE_PRIVATE_EXTENSIONS = [
    # Excess protector: 0.5% min 5,000 up to KES 1.5M; 0.25% min 6,000 above (the card varies it by band).
    _ext("excess_protector", "Excess protector (Own Damage)", 0.5, 5000, max_sum_insured=1500000),
    _ext("excess_protector", "Excess protector (Own Damage)", 0.25, 6000, min_sum_insured=1500000.01),
    _ext("pvt", "Political violence and terrorism (PVT)", 0.25, 2500),
    _ext("loss_of_use", "Loss of use (10 days)", flat=3000, limit_label="10 days"),
]

HERITAGE_CLASSES = [
    {
        "code": "motor_private",
        "label": "Private Vehicles - individual (HICK)",
        "min_sum_insured": 500000,
        "max_vehicle_age_years": 15,
        "source_document": HERITAGE_SOURCE_PRIVATE,
        "data_confidence": "verified",
        "notes": (
            "Comprehensive: up to KES 1M every model is 7% (min 50,000). Above KES 1M the rate depends on the model: "
            "'other models' 4.75% / 3.5% / 3% and 'high risk models' 5% / 4% / 3% (minimums 70,000 / 71,250-75,000 / "
            "87,500); rare models (Porsche) 3.5% min 50,000 from KES 500,000. Third Party Only is KES 10,000 per unit. "
            "Minimum sum insured KES 500,000, vehicle age limit 15 years. NOT applied automatically: Heritage's "
            "'Autocorrect' discount (2.5% on basic premium for vehicles of KES 500,000-1.5M, 7.5% above KES 1.5M), "
            "and corporate clients are referred to Heritage HQ. The excess protector for rare models above KES 500,000 "
            "is priced by value band (the card's 0.25% min 6,000 applies from KES 1.5M). Heritage's card states no "
            "excesses or included benefits, so none are shown."
        ),
        "tiers": [
            _comp(7.0, 50000, 0, 1000000, "All models, up to KES 1M", 1),
            _comp(4.75, 70000, 1000000.01, 1500000, "Other models, above KES 1M - 1.5M", 2),
            _comp(3.5, 71250, 1500000.01, 2500000, "Other models, above KES 1.5M - 2.5M", 3),
            _comp(3.0, 87500, 2500000.01, None, "Other models, above KES 2.5M", 4),
            _comp(5.0, 70000, 1000000.01, 1500000, "High risk models, above KES 1M - 1.5M", 5, group="high_risk"),
            _comp(4.0, 75000, 1500000.01, 2500000, "High risk models, above KES 1.5M - 2.5M", 6, group="high_risk"),
            _comp(3.0, 87500, 2500000.01, None, "High risk models, above KES 2.5M", 7, group="high_risk"),
            _comp(3.5, 50000, 500000, None, "Rare models (Porsche), above KES 500,000", 8, group="rare"),
            _tpo(10000, "Third Party Only - per unit (individuals and corporate)", 1),
        ],
        "extensions": _HERITAGE_PRIVATE_EXTENSIONS,
        "excesses": [],
        "free_benefits": [],
    },
    {
        "code": "motor_private_corporate",
        "label": "Private Vehicles - corporate (HICK)",
        "min_sum_insured": 500000,
        "max_vehicle_age_years": 15,
        "source_document": HERITAGE_SOURCE_PRIVATE,
        "data_confidence": "verified",
        "notes": (
            "Corporate comprehensive rates are not on Heritage's card (\"To be referred to Heritage HQ for ratings\"), "
            "so no online comprehensive price is given. Third Party Only is KES 10,000 per unit for individuals and "
            "corporate clients alike."
        ),
        "tiers": [
            _refer("comprehensive", "Corporate clients - referred to Heritage HQ for rating", 1),
            _tpo(10000, "Third Party Only - per unit", 1),
        ],
        "extensions": [],
        "excesses": [],
        "free_benefits": [],
    },
    {
        "code": "motor_commercial_general_cartage",
        "label": "Motor Commercial - General Cartage",
        "source_document": HERITAGE_SOURCE_COMMERCIAL,
        "data_confidence": "verified",
        "notes": (
            "Comprehensive 4.8% (non-fleet); fleet is 4.5% and fleet Third Party Only is per unit KES 15,000 (up to 8 "
            "tons) / 20,000 / 25,000 / prime mover 20,000 - fleet rates are not applied automatically. Extra "
            "benefits: excess protector 0.5% of sum insured min KES 12,500; PVT 0.3% min KES 3,000. The card states "
            "no minimum premium, minimum value or vehicle age limit for commercial vehicles, and no Third Party Only "
            "premium over 30 tons (referral)."
        ),
        "tiers": [
            _comp(4.8, None, None, None, "Non-fleet (fleet: 4.5% - not applied)", 1, unit="none"),
            _tpo(20000, "Up to 8 tons", 1, 0, 8, "tonnes"),
            _tpo(25000, "Over 8 - 20 tons", 2, 8.01, 20, "tonnes"),
            _tpo(30000, "Over 20 - 30 tons", 3, 20.01, 30, "tonnes"),
            _refer("tpo", "Over 30 tons - not on the card, referral", 4, 30.01, None, "tonnes"),
        ],
        "extensions": [
            _ext("excess_protector", "Excess protector (Own Damage)", 0.5, 12500),
            _ext("pvt", "Political violence and terrorism (PVT)", 0.3, 3000),
        ],
        "excesses": [],
        "free_benefits": [],
    },
    {
        "code": "motor_commercial_prime_mover",
        "label": "Motor Commercial - Prime Mover (General Cartage)",
        "source_document": HERITAGE_SOURCE_COMMERCIAL,
        "data_confidence": "verified",
        "notes": (
            "The card lists the Prime Mover under General Cartage Third Party Only: KES 25,000 single unit (fleet KES "
            "20,000 per unit). It gives no comprehensive rate for prime movers, so none is quoted online."
        ),
        "tiers": [
            _refer("comprehensive", "Prime mover comprehensive - not on the card, referral", 1, unit="none"),
            _tpo(25000, "Prime mover - single unit", 1),
        ],
        "extensions": [],
        "excesses": [],
        "free_benefits": [],
    },
    {
        "code": "motor_commercial_own_goods",
        "label": "Motor Commercial - Own Goods",
        "source_document": HERITAGE_SOURCE_COMMERCIAL,
        "data_confidence": "verified",
        "notes": (
            "Comprehensive is stated only for 3 tons and below (4.0%); the card gives no rate above 3 tons, which is "
            "therefore quoted on referral. Extra benefits: excess protector 0.5% min KES 10,000 (pick-ups and small "
            "lorries up to 3 tonnes; KES 12,000 minimum for all other vehicles above 3 tonnes), PVT 0.3% min KES "
            "3,000. Fleet Third Party Only per unit: KES 10,000 / 12,500 / 18,000 - not applied automatically."
        ),
        "tiers": [
            _comp(4.0, None, 0, 3, "3 tons and below", 1, unit="tonnes"),
            _refer("comprehensive", "Above 3 tons - not on the card, referral", 2, 3.01, None, "tonnes"),
            _tpo(12000, "Up to 3 tons", 1, 0, 3, "tonnes"),
            _tpo(15000, "Over 3 - 8 tons", 2, 3.01, 8, "tonnes"),
            _tpo(22500, "Over 8 tons", 3, 8.01, None, "tonnes"),
        ],
        "extensions": [
            _ext("excess_protector", "Excess protector (Own Damage)", 0.5, 10000,
                 limit_label="Pick-ups and small lorries up to 3 tonnes"),
            _ext("pvt", "Political violence and terrorism (PVT)", 0.3, 3000),
        ],
        "excesses": [],
        "free_benefits": [],
    },
    {
        "code": "motor_commercial_institutional",
        "label": "Motor Commercial - Institutional Vehicles",
        "source_document": HERITAGE_SOURCE_COMMERCIAL,
        "data_confidence": "needs_review",
        "notes": (
            "Comprehensive 3.5%. The card places Institutional Vehicles under Own Goods and lists the excess "
            "protector as 0.5% min KES 10,000 for pick-ups and small lorries up to 3 tonnes and KES 12,000 for 'all "
            "other vehicles above 3 tonnes'; the higher KES 12,000 minimum is used here as the nearer fit for "
            "institutional buses and vans - confirm with Heritage. No Third Party Only premium is stated for this class."
        ),
        "tiers": [_comp(3.5, None, None, None, "Institutional vehicles", 1, unit="none")],
        "extensions": [
            _ext("excess_protector", "Excess protector (Own Damage)", 0.5, 12000),
            _ext("pvt", "Political violence and terrorism (PVT)", 0.3, 3000),
        ],
        "excesses": [],
        "free_benefits": [],
    },
]


# ----------------------------------------------------------------------------- SANLAM ALLIANZ

SANLAM_GROUPS = [
    {
        "code": "declaration_of_use",
        "label": "Probox, Succeed, Sienta, Noah and Voxy",
        "makes": [],
        "models": [f"toyota|{m}" for m in ("probox", "succeed", "sienta", "noah", "voxy")],
        "max_vehicle_age_years": 10,
        "notes": "Higher rates, up to 10 years old only; a declaration of use is required before onboarding.",
    },
    {
        "code": "rare",
        "label": "Rare and unique models",
        "makes": ["acura", "cadillac", "ferrari", "lamborghini", "maserati", "dodge", "mclaren", "bugatti", "pagani", "koenigsegg"],
        "models": [],
        "notes": (
            "The card refers all models of Acura, Cadillac, Ferrari, Lamborghini, Maserati and Dodge, 'all super "
            "cars' and 'American trucks' to underwriting. McLaren, Bugatti, Pagani and Koenigsegg are included here as "
            "the supercar makes; American trucks cannot be recognised by make alone."
        ),
    },
]

_SAZ_Q = "Kes."


def _saz_standard_free():
    band = {"max_sum_insured": 2500000}
    return [
        _free("windscreen", "Windscreen", 50000, **band),
        _free("car_entertainment", "Car entertainment system", 50000, **band),
        _free("third_party_property_damage", "Third party property damage limit", 5000000, **band),
        _free("third_party_bodily_injury", "Third party bodily injuries", None, "Kes.3,000,000 per person, Kes.20,000,000 per event", **band),
        _free("passenger_legal_liability", "Passenger legal liability", None, "Kes.3,000,000 per passenger, Kes.20,000,000 per event", **band),
        _free("emergency_medical", "Emergency medical expenses", 50000, **band),
        _free("riot_strike", "Riot, strike and civil commotion", None, "Covered", **band),
        _free("towing", "Towing / recovery expenses", 50000, **band),
        _free("repair_authority", "Repair authority", 50000, **band),
        _free("no_blame_no_excess", "No blame, no excess", None, "Covered (police abstract blaming a named third party)", **band),
        _free("emergency_assist", "Sanlam Allianz Emergency Assist (road rescue, ambulance and security response)", None, "Inclusive", **band),
        _free("geographical_area", "Geographical area", None, "East Africa, subject to Yellow Card procedures", **band),
    ]


def _saz_premier_free():
    band = {"min_sum_insured": 2500000.01}
    return [
        _free("windscreen", "Windscreen", 100000, **band),
        _free("car_entertainment", "Car entertainment system", 100000, **band),
        _free("third_party_property_damage", "Third party property damage limit", 30000000, **band),
        _free("third_party_bodily_injury", "Third party bodily injuries", None, "Kes.3,000,000 per person, Kes.20,000,000 per event", **band),
        _free("passenger_legal_liability", "Passenger legal liability", None, "Kes.3,000,000 per passenger, Kes.20,000,000 per event", **band),
        _free("emergency_medical", "Emergency medical expenses", 200000, **band),
        _free("riot_strike", "Riot, strike and civil commotion", None, "Covered", **band),
        _free("towing", "Towing / recovery expenses", 100000, **band),
        _free("repair_authority", "Repair authority", 100000, **band),
        _free("agreed_value", "Agreed value benefit", None, "Covered (as per policy wording)", **band),
        _free("no_blame_no_excess", "No blame, no excess", None, "Covered (police abstract blaming a named third party)", **band),
        _free("emergency_assist", "Sanlam Allianz Emergency Assist (road rescue, ambulance and security response)", None, "Inclusive", **band),
        _free("geographical_area", "Geographical area", None, "East Africa, subject to Yellow Card procedures", **band),
        _free("enhanced_personal_accident", "Enhanced personal accident cover for the insured", None,
              "Death and PTD Kes.1M each; hospital cash 7,500; TTD 15,000 a week (52 wks); medical 200,000; "
              "appliances 25,000; bereavement 100,000", **band),
        _free("forced_atm_withdrawal", "Forced ATM withdrawal", 50000, **band),
        _free("out_of_station_accommodation", "Out of station accommodation", 20000, **band),
        _free("personal_effects_keys", "Personal effects and loss of keys", 20000, **band),
    ]


_SAZ_PRIVATE_EXCESSES = [
    _pct_excess("own_damage", 2.5, 30000, "Own Damage / Partial Theft - 2.5% of sum insured, minimum Kes.30,000"),
    _pct_excess("theft_with_antitheft", 10, 30000, "Theft with anti-theft device - 10% of sum insured, minimum Kes.30,000"),
    _pct_excess("theft_without_antitheft", 20, 30000, "Theft without anti-theft device - 20% of sum insured, minimum Kes.30,000"),
    _pct_excess("theft_with_tracking", 2.5, 30000, "Theft with tracking device - 2.5% of sum insured, minimum Kes.30,000"),
    _flat_excess("third_party_bodily_injury", 30000, "Third Party Bodily Injury - Kes.30,000"),
    _flat_excess("third_party_property_damage", 30000, "Third Party Property Damage - Kes.30,000"),
    _flat_excess("novice_driver", 10000, "New and young drivers - Kes.10,000 additional (below 1 year experience / under 23 years old)"),
]

_SAZ_PRIVATE_EXTENSIONS = [
    # Excess protector: 0.25% min 5,000 up to KES 1.5M; inclusive above.
    _ext("excess_protector", "Own Damage / Partial Theft excess protector", 0.25, 5000, max_sum_insured=1500000),
    _ext("excess_protector", "Own Damage / Partial Theft excess protector", flat=0, min_sum_insured=1500000.01, included=True),
    # Terrorism, sabotage and political risks: 0.25% min 3,000 (Standard); 0.25% (Premier, above KES 2.5M).
    _ext("pvt", "Terrorism, sabotage and political risks", 0.25, 3000, max_sum_insured=2500000),
    _ext("pvt", "Terrorism, sabotage and political risks", 0.25, None, min_sum_insured=2500000.01),
    # Loss of use: premium is 15% of the limit (per day x 30 days).
    _ext("loss_of_use", "Loss of use (Kes.3,000 a day, up to 30 days, 3-day time excess)", flat=13500,
         limit_label="Kes.3,000 per day, maximum 30 days", max_sum_insured=2500000,
         notes="Premium is 15% of the limit (Kes.3,000 x 30 days = Kes.90,000)."),
    _ext("loss_of_use", "Loss of use (Kes.5,000 a day, up to 30 days, no time excess)", flat=22500,
         limit_label="Kes.5,000 per day, maximum 30 days", min_sum_insured=2500000.01,
         notes="Premium is 15% of the limit (Kes.5,000 x 30 days = Kes.150,000)."),
]

# Commercial free benefits and excesses (own goods and general cartage share the benefits; excesses differ).
_SAZ_COMMERCIAL_FREE = [
    _free("windscreen", "Windscreen", 100000),
    _free("car_entertainment", "Car entertainment system", 50000),
    _free("third_party_property_damage", "Third party property damage limit", 20000000),
    _free("third_party_bodily_injury", "Third party bodily injuries", None, "Kes.3,000,000 per person, Kes.20,000,000 per event"),
    _free("passenger_legal_liability", "Passenger legal liability", None, "Kes.3,000,000 per passenger, Kes.20,000,000 per event"),
    _free("emergency_medical", "Emergency medical expenses", 50000),
    _free("riot_strike", "Riot, strike and civil commotion", None, "Covered"),
    _free("towing", "Towing / recovery expenses", 200000, "Up to Kes.200,000 (reimbursement)"),
    _free("repair_authority", "Repair authority", 200000, "Up to Kes.200,000 (net of excess)"),
    _free("emergency_assist", "Sanlam Allianz Emergency Assist (road rescue, ambulance and security response)", None, "Inclusive"),
    _free("geographical_area", "Geographical area", None, "East Africa, subject to Yellow Card procedures"),
]

_SAZ_OWN_GOODS_EXCESSES = [  # "Own Goods and all other Motor Commercial classes not specifically mentioned"
    _pct_excess("own_damage", 5, 50000, "Own Damage / Partial Theft - 5% of value, minimum Kes.50,000"),
    _pct_excess("theft_with_tracking", 2.5, 30000, "Theft with tracking device - 2.5% of value, minimum Kes.30,000"),
    _pct_excess("theft_with_antitheft", 10, 30000, "Theft with anti-theft device - 10% of value, minimum Kes.30,000"),
    _pct_excess("theft_without_antitheft", 20, 30000, "Theft without anti-theft - 20% of value, minimum Kes.30,000"),
    _flat_excess("third_party_bodily_injury", 20000, "Third Party Bodily Injury - Kes.20,000"),
    _flat_excess("third_party_property_damage", 20000, "Third Party Property Damage - Kes.20,000"),
    _flat_excess("young_driver", 20000, "Young driver (below 25 years) - Kes.20,000 additional"),
    _flat_excess("novice_driver", 50000, "Novice driver (below 2 years experience) - Kes.50,000 additional"),
]
_SAZ_CARTAGE_EXCESSES = [  # "General Cartage, Fire engines and Ambulances"
    _pct_excess("own_damage", 5, 50000, "Own Damage - 5% of value, minimum Kes.50,000"),
    _pct_excess("theft_with_tracking", 5, 50000, "Theft with tracking device - 5% of value, minimum Kes.50,000"),
    _pct_excess("theft_with_antitheft", 10, 50000, "Theft with anti-theft device - 10% of value, minimum Kes.50,000"),
    _pct_excess("theft_without_antitheft", 25, 50000, "Theft without anti-theft - 25% of value, minimum Kes.50,000"),
    _flat_excess("third_party_bodily_injury", 20000, "Third Party Bodily Injury - Kes.20,000"),
    _flat_excess("third_party_property_damage", 20000, "Third Party Property Damage - Kes.20,000"),
    _flat_excess("young_driver", 20000, "Young driver (below 25 years) - Kes.20,000 additional"),
    _flat_excess("novice_driver", 50000, "Novice driver (below 5 years experience) - Kes.50,000 additional"),
]

_PLL_500 = _ext("pll", "Passenger legal liability (per passenger)", flat=500, basis="per_person")
_PLL_250 = _ext("pll", "Passenger legal liability (per passenger)", flat=250, basis="per_person")
_PARTIAL_THEFT_EP = _ext("excess_protector_partial_theft", "Partial theft excess protector", 0.5, 5000)
_COMM_PVT = _ext("pvt", "Terrorism, sabotage and political risks", 0.35, 5000)
_OD_EP_OPTIONAL = _ext("excess_protector", "Own Damage excess protector", 0.5, 5000)


def _included(code, label):
    return _ext(code, label, flat=0, included=True)


_SAZ_TPO_NOTE = (
    "Third Party Only and Third Party Fire & Theft are accepted by Sanlam Allianz only on an accommodation basis "
    "(together with non-motor property business - Home, SME or Personal Accident - of at least Kes.5,000 premium), "
    "so they cannot be sold online on their own and are not quoted. "
)
_SAZ_FLEET_NOTE = "Fleets (individual: 3 units under one name; corporate: 5 units) are quoted on referral and not priced online. "


def _saz_commercial_class(code, label, rate, min_premium, extensions, excesses, free=None, notes="", tiers_unit="none",
                          max_age=15, **extra):
    return {
        "code": code,
        "label": label,
        "max_vehicle_age_years": max_age,
        "comprehensive_ineligible_action": "decline",
        "source_document": SANLAM_SOURCE,
        "data_confidence": "verified",
        "notes": _SAZ_TPO_NOTE + _SAZ_FLEET_NOTE + notes,
        "tiers": [_comp(rate, min_premium, None, None, f"{rate}%" + (f", minimum Kes.{min_premium:,}" if min_premium else ""), 1, unit=tiers_unit)],
        "extensions": extensions,
        "excesses": copy.deepcopy(excesses),
        "free_benefits": copy.deepcopy(free) if free is not None else [],
        **extra,
    }


_SAZ_INSTITUTIONAL_EXT = [
    _included("excess_protector", "Own Damage / Partial Theft excess protector"),
    _included("excess_protector_partial_theft", "Partial theft excess protector"),
    _PLL_250,
    _COMM_PVT,
]

SANLAM_CLASSES = [
    {
        "code": "motor_private",
        "label": "Motor Private Car - Standard Auto and Premier Auto",
        "min_sum_insured": 500000,
        "max_vehicle_age_years": 15,
        "comprehensive_ineligible_action": "decline",
        "source_document": SANLAM_SOURCE,
        "data_confidence": "verified",
        "notes": (
            _SAZ_TPO_NOTE + _SAZ_FLEET_NOTE +
            "Standard Auto (KES 500,000 - 2.5M): 6% / 5% / 4%, minimum premium Kes.50,000 excluding levies and extra "
            "benefits; Probox, Succeed, Sienta, Noah and Voxy are 7.5% / 7.25% / 7% and only up to 10 years old. "
            "Vehicles of Kes.2,500,001 - 15,000,000 are Premier Auto at 3% (up to 15 years) with its larger included "
            "benefits; above Kes.15,000,000 and rare/unique models are quoted on referral. Rates are for new "
            "business: renewals are 'as per renewal notice' with loss-ratio loading (above 60%) - not applied. If "
            "the value changes band after valuation, the new band applies. Not applied: Premier's windscreen limit "
            "above Kes.100,000 (10% of the additional value)."
        ),
        "tiers": [
            _comp(6.0, 50000, 0, 1000000, "Standard Auto: Kes.500,000 - 1,000,000", 1),
            _comp(5.0, 50000, 1000000.01, 1500000, "Standard Auto: Kes.1,000,001 - 1,500,000", 2),
            _comp(4.0, 50000, 1500000.01, 2500000, "Standard Auto: Kes.1,500,001 - 2,500,000", 3),
            _comp(3.0, None, 2500000.01, 15000000, "Premier Auto: Kes.2,500,001 - 15,000,000", 4),
            _refer("comprehensive", "Above Kes.15,000,000 - refer to underwriting (Head Office)", 5, 15000000.01, None),
            _comp(7.5, 50000, 0, 1000000, "Probox, Succeed, Sienta, Noah and Voxy: Kes.500,000 - 1,000,000", 6, group="declaration_of_use"),
            _comp(7.25, 50000, 1000000.01, 1500000, "Probox, Succeed, Sienta, Noah and Voxy: Kes.1,000,001 - 1,500,000", 7, group="declaration_of_use"),
            _comp(7.0, 50000, 1500000.01, 2500000, "Probox, Succeed, Sienta, Noah and Voxy: Kes.1,500,001 - 2,500,000", 8, group="declaration_of_use"),
            _refer("comprehensive", "Rare and unique models - refer to underwriting (Head Office)", 9, 0, None, group="rare"),
        ],
        "extensions": _SAZ_PRIVATE_EXTENSIONS,
        "excesses": _SAZ_PRIVATE_EXCESSES,
        "free_benefits": _saz_standard_free() + _saz_premier_free(),
    },
    _saz_commercial_class(
        "motor_commercial_own_goods", "Motor Commercial - Own Goods", 4.5, 50000,
        [_included("excess_protector", "Own Damage excess protector"), _included("pvt", "Terrorism, sabotage and political risks"),
         _PARTIAL_THEFT_EP, _PLL_500],
        _SAZ_OWN_GOODS_EXCESSES, _SAZ_COMMERCIAL_FREE,
        "4.5% inclusive of the Own Damage excess protector and PVT. Partial theft excess protector 0.5% min Kes.5,000 is optional.",
    ),
    _saz_commercial_class(
        "motor_commercial_general_cartage", "Motor Commercial - General Cartage", 4.5, 100000,
        [_included("excess_protector", "Own Damage excess protector"), _included("pvt", "Terrorism, sabotage and political risks"),
         _PARTIAL_THEFT_EP, _PLL_500],
        _SAZ_CARTAGE_EXCESSES, _SAZ_COMMERCIAL_FREE,
        "4.5% inclusive of the Own Damage excess protector and PVT. The card gives no comprehensive rate for prime "
        "movers, which are therefore not quoted online. Petroleum tankers are referred to underwriting (HQ).",
    ),
    _saz_commercial_class(
        "psv_tour_vehicle", "Tourist Service Vehicle (TSV) - chauffeur driven tour vehicles", 6.0, 50000,
        [_included("excess_protector", "Own Damage excess protector"), _included("pvt", "Terrorism, sabotage and political risks"),
         _PARTIAL_THEFT_EP, _PLL_500],
        _SAZ_OWN_GOODS_EXCESSES, _SAZ_COMMERCIAL_FREE,
        "6% inclusive of the Own Damage excess protector and PVT. Corporates: the vehicle must be registered in the "
        "TSV company's name; non-corporates must provide a signed service contract with a TSV company. Excess: the "
        "card's schedule for 'all other Motor Commercial classes'.",
    ),
    _saz_commercial_class(
        "driving_school", "Driving School Vehicles", 5.5, 50000,
        [_OD_EP_OPTIONAL, _PARTIAL_THEFT_EP, _COMM_PVT, _PLL_500],
        _SAZ_OWN_GOODS_EXCESSES, _SAZ_COMMERCIAL_FREE,
        "5.5%; the vehicle must be registered in the driving school's name. Excess: the card's schedule for 'all other "
        "Motor Commercial classes'.",
    ),
    _saz_commercial_class(
        "institution_corporate_bus", "Motor Commercial Institutional - buses and vans for schools, churches and institutions", 3.5, None,
        copy.deepcopy(_SAZ_INSTITUTIONAL_EXT), _SAZ_OWN_GOODS_EXCESSES, _SAZ_COMMERCIAL_FREE,
        "3.5% plus, inclusive of the Own Damage / Partial theft excess protector; passenger legal liability is Kes.250 "
        "per passenger. The vehicle must be registered in the institution's name. Excess: the card's schedule for 'all "
        "other Motor Commercial classes'.",
    ),
    _saz_commercial_class(
        "school_bus", "Motor Commercial Institutional - school buses and vans", 3.5, None,
        copy.deepcopy(_SAZ_INSTITUTIONAL_EXT), _SAZ_OWN_GOODS_EXCESSES, _SAZ_COMMERCIAL_FREE,
        "Sanlam Allianz rates school buses under its Institutional class: 3.5% plus, inclusive of the Own Damage / "
        "Partial theft excess protector; passenger legal liability is Kes.250 per passenger. The vehicle must be "
        "registered in the institution's name.",
    ),
    _saz_commercial_class(
        "tractor_special_type", "Special Vehicles - agricultural and forestry (tractors, harvesters, cranes, forklifts, rollers, excavators)", 3.5, 30000,
        [_included("excess_protector", "Own Damage excess protector"), _PARTIAL_THEFT_EP, _COMM_PVT, _PLL_500],
        _SAZ_OWN_GOODS_EXCESSES, _SAZ_COMMERCIAL_FREE,
        "3.5% inclusive of the Own Damage excess protector; cover excludes concrete transit mixers (referred to "
        "underwriting, as are cranes/forklifts/rollers/excavators Third Party Only).",
    ),
    _saz_commercial_class(
        "ambulance_fire", "Special Vehicles - ambulances and fire fighters", 6.0, 50000,
        [_included("excess_protector", "Own Damage excess protector"), _PARTIAL_THEFT_EP, _COMM_PVT, _PLL_500],
        _SAZ_CARTAGE_EXCESSES, _SAZ_COMMERCIAL_FREE,
        "6% inclusive of the Own Damage excess protector, for ambulances and fire fighters alike. Excess: the General "
        "Cartage, Fire engines and Ambulances schedule.",
    ),
    {
        "code": "psv_taxi",
        "label": "Online cabs (e-hailing taxis)",
        "min_sum_insured": 850000,
        "max_vehicle_age_years": 10,
        "comprehensive_ineligible_action": "decline",
        "psv_types": ["taxi_online"],
        "source_document": SANLAM_SOURCE,
        "data_confidence": "verified",
        "notes": (
            "Online cabs only (the quote form's 'Taxi - online'); yellow-line and chauffeur-driven taxis are not on the "
            "card (PSV private hire is corporate only, by referral). Comprehensive 6.5% (min Kes.75,000) gross, "
            "inclusive of political violence and terrorism; passenger legal liability Kes.500 per passenger. New "
            "business only: minimum sum insured Kes.850,000, maximum age 10 years. No excess protector, no Third Party "
            "Only or Third Party Fire & Theft. Loss-ratio loading above 60% not applied. Cover includes special perils "
            "(flood, earthquake, convulsions of nature), cover in custody of a motor trader and no-blame-no-excess."
        ),
        "tiers": [_comp(6.5, 75000, None, None, "6.5% gross, minimum Kes.75,000 (new business)", 1, unit="none")],
        "extensions": [_included("pvt", "Political violence and terrorism"), _PLL_500],
        "excesses": [
            _pct_excess("own_damage", 10, 50000, "Own Damage - 10% of sum insured, minimum Kes.50,000"),
            _pct_excess("partial_theft", 10, 50000, "Partial theft - 10% of sum insured, minimum Kes.50,000"),
            _pct_excess("theft_with_antitheft", 10, 50000, "Theft with anti-theft device - 10% of sum insured, minimum Kes.50,000"),
            _pct_excess("theft_without_antitheft", 30, 50000, "Theft without anti-theft device - 30% of sum insured, minimum Kes.50,000"),
            _flat_excess("third_party_bodily_injury", 50000, "Third Party Bodily Injury - Kes.50,000 additional"),
            _flat_excess("third_party_property_damage", 50000, "Third Party Property Damage - Kes.50,000 additional"),
            _flat_excess("novice_driver", 50000, "Novice and young drivers - Kes.50,000 additional"),
        ],
        "free_benefits": [
            _free("windscreen", "Windscreen / glass", 50000),
            _free("car_entertainment", "Car entertainment", 50000),
            _free("towing", "Towing and recovery expenses", 50000),
            _free("repair_authority", "Authorized repair", 50000),
            _free("emergency_medical", "Medical expenses", 50000),
            _free("third_party_property_damage", "Third party property damage", 5000000),
            _free("third_party_bodily_injury", "Third party bodily injury", None, "Kes.3 million per person, Kes.20 million per event"),
            _free("passenger_legal_liability", "Passenger legal liability", None, "Kes.3 million per person, Kes.20 million per event"),
            _free("riot_strike", "Riot, strike and civil commotion", None, "Included"),
            _free("special_perils", "Special perils - flood, earthquake and other convulsions of nature", None, "Included"),
            _free("motor_trader_custody", "Cover whilst in custody of a motor trader", None, "Included"),
            _free("no_blame_no_excess", "No blame, no excess", None, "Subject to police abstract blaming the third party vehicle"),
            _free("emergency_assist", "Emergency assist", None, "Included"),
            _free("geographical_area", "Geographical area", None, "Kenya"),
        ],
    },
]


# ----------------------------------------------------------------------------- PIONEER corrections
# Pioneer's updated rating card gives the same rates as were already loaded, but describes which benefits are
# included, charged or not offered per class. Those were not modelled: every Pioneer class inherited the same
# provider-wide extras, so e.g. a motorcycle was offered an excess protector the card says it does not have, and a
# KES 1.5M car was offered an excess protector that its rate already includes.

PIONEER_PROVIDER_NAME = "Pioneer Insurance Kenya"

# Provider-wide extra added to Pioneer: the card's second courtesy car option (the first, KES 4,500, already exists).
PIONEER_NEW_PROVIDER_EXTENSIONS = [
    _ext("courtesy_car_20_days", "Courtesy car (20 days)", flat=7500, limit_amount=60000, limit_label="20 days / Kes.60,000"),
]

_P_PVT_FREE_UP_TO_5M = [
    _ext("pvt", "Political violence and terrorism (PVT)", flat=0, included=True, max_sum_insured=5000000),
    _ext("pvt", "Political violence and terrorism (PVT)", 0.25, 2500, min_sum_insured=5000000.01),
]


def _off(*codes):
    """Class-scoped 'not offered' rows that suppress Pioneer's provider-wide extras for a class."""
    return [_ext(code, code, flat=0, disabled=True) for code in codes]


_P_INCL_EP = _ext("excess_protector", "Own damage excess protector", flat=0, included=True)

# class code -> the class-scoped extension rows to add (inserted only where the class has none for that code)
PIONEER_CLASS_EXTENSIONS = {
    "motor_private": [
        _ext("excess_protector", "Own damage excess protector", 0.25, 5000, max_sum_insured=999999),
        _ext("excess_protector", "Own damage excess protector", flat=0, included=True, min_sum_insured=1000000),
        _ext("pvt", "Political violence and terrorism (PVT)", 0.25, 2500, max_sum_insured=999999),
        _ext("pvt", "Political violence and terrorism (PVT)", flat=0, included=True, min_sum_insured=1000000),
        *_off("pll"),
    ],
    "motor_private_fleet_individual": [
        copy.deepcopy(_P_INCL_EP),
        _ext("pvt", "Political violence and terrorism (PVT)", flat=0, included=True),
        *_off("pll"),
    ],
    "motor_commercial_hybrid": [copy.deepcopy(_P_INCL_EP), *copy.deepcopy(_P_PVT_FREE_UP_TO_5M),
                                *_off("courtesy_car", "courtesy_car_20_days", "pll")],
    "farm_warehouses": [_ext("excess_protector", "Own damage excess protector", 0.5, 5000), *copy.deepcopy(_P_PVT_FREE_UP_TO_5M),
                        *_off("courtesy_car", "courtesy_car_20_days", "pll")],
    "construction": [_ext("excess_protector", "Own damage excess protector", 0.5, 5000), *copy.deepcopy(_P_PVT_FREE_UP_TO_5M),
                     *_off("courtesy_car", "courtesy_car_20_days", "pll")],
    "school_bus": [
        copy.deepcopy(_P_INCL_EP), *copy.deepcopy(_P_PVT_FREE_UP_TO_5M),
        _ext("pll", "Passenger legal liability - hire to non-affiliated groups (per head)", flat=500, basis="per_person"),
        _ext("pll_affiliated", "Passenger legal liability - hire to affiliated groups (per seat)", flat=250, basis="per_person"),
        *_off("courtesy_car", "courtesy_car_20_days"),
    ],
    "motorcycle_corporate_delivery": _off("excess_protector", "pvt", "courtesy_car", "courtesy_car_20_days", "pll"),
    "tuktuk_corporate_delivery": _off("excess_protector", "pvt", "courtesy_car", "courtesy_car_20_days", "pll"),
    "psv_taxi": [_ext("pvt", "Political violence and terrorism (PVT)", flat=0, included=True),
                 *_off("excess_protector", "courtesy_car", "courtesy_car_20_days")],
    "psv_tour_vehicle": [copy.deepcopy(_P_INCL_EP), *copy.deepcopy(_P_PVT_FREE_UP_TO_5M), *_off("courtesy_car", "courtesy_car_20_days")],
    "asset_zero_mileage": [copy.deepcopy(_P_INCL_EP), _ext("pvt", "Political violence and terrorism (PVT)", flat=0, included=True),
                           *_off("courtesy_car", "courtesy_car_20_days", "pll")],
}

# Where the card's rate cell says "inclusive of EP & PVT" but its benefits column also lists an excess protector /
# PVT price, the rate cell is followed and the class is flagged for confirmation with Pioneer.
PIONEER_NEEDS_REVIEW = {
    "school_bus": "Rate is stated 'inclusive of EP & PVT' but the benefits column also lists an excess protector price (0.5% min 5,000): treated as included - confirm with Pioneer.",
    "psv_tour_vehicle": "Rate is stated 'inclusive of EP & PVT' but the benefits column also lists an excess protector price (0.5% min 5,000): treated as included. The rate itself prints as '5.%' on the card and is read as 5% - confirm with Pioneer.",
    "asset_zero_mileage": "Rate is stated 'inclusive of EP & PVT' but the benefits column also lists excess protector (0.5% min 5,000) and PVT (0.25% min 2,500) prices: treated as included - confirm with Pioneer.",
}

# Pioneer's card describes ONE commercial 'hybrid' rate for Own Goods and General Cartage alike. Those two canonical
# classes are what the quote form selects (and what a plain "commercial" quote defaults to), so they are cloned from
# the hybrid class; without them Pioneer was never quoted for ordinary commercial vehicles.
PIONEER_HYBRID_CLONES = [
    ("motor_commercial_own_goods", "Motor Commercial - Own Goods (Pioneer hybrid cover)"),
    ("motor_commercial_general_cartage", "Motor Commercial - General Cartage (Pioneer hybrid cover)"),
]

# The card's UBER row covers online-platform taxis only.
PIONEER_PSV_TAXI_TYPES = ["taxi_online"]


def apply_pioneer_updates(pioneer_classes: list[dict]) -> None:
    """Brings the Pioneer class definitions (used when seeding a FRESH database) in line with the updated card.
    Existing databases get the same changes through migration 0041, from the same data above."""
    by_code = {c["code"]: c for c in pioneer_classes}
    for code, rows in PIONEER_CLASS_EXTENSIONS.items():
        if code in by_code:
            by_code[code].setdefault("extensions", []).extend(copy.deepcopy(rows))
    for code, note in PIONEER_NEEDS_REVIEW.items():
        if code in by_code:
            by_code[code]["data_confidence"] = "needs_review"
            by_code[code]["notes"] = ((by_code[code].get("notes") or "") + " " + note).strip()
    if "psv_taxi" in by_code:
        by_code["psv_taxi"]["psv_types"] = list(PIONEER_PSV_TAXI_TYPES)
    hybrid = by_code.get("motor_commercial_hybrid")
    if hybrid:
        for code, label in PIONEER_HYBRID_CLONES:
            if code not in by_code:
                clone = copy.deepcopy(hybrid)
                clone["code"], clone["label"] = code, label
                pioneer_classes.append(clone)
