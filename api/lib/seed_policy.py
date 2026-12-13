"""Policy v1.3 as machine-readable rules (seed for policy version 1).

Every rule quotes the clause or table row it comes from, exactly as it appears in
policy/Nusantara_Corp_Travel_Expense_Policy_v1.3.docx (table rows are cells joined by " | ").
"""
from __future__ import annotations

from .policy_converter import canonical_key

DOMESTIC_PER_DIEM = [
    # key, province, out_of_town, in_town, quote
    ("jakarta", "DKI Jakarta", None, 210000, "Jakarta (home) | DKI Jakarta | — | 210,000"),
    ("batam", "Kepulauan Riau", 370000, None, "Batam | Kepulauan Riau | 370,000 | —"),
    ("surabaya", "Jawa Timur", 410000, None, "Surabaya | Jawa Timur | 410,000 | —"),
    ("denpasar", "Bali", 480000, None, "Denpasar | Bali | 480,000 | —"),
    ("makassar", "Sulawesi Selatan", 430000, None, "Makassar | Sulawesi Selatan | 430,000 | —"),
    ("bandung", "Jawa Barat", 430000, None, "Bandung | Jawa Barat | 430,000 | —"),
    ("semarang", "Jawa Tengah", 370000, None, "Semarang | Jawa Tengah | 370,000 | —"),
    ("medan", "Sumatera Utara", 370000, None, "Medan | Sumatera Utara | 370,000 | —"),
]

DOMESTIC_HOTEL = [
    ("Kepulauan Riau", (2481000, 1388000, 792000), "Batam (Kepulauan Riau) | 2,481,000 | 1,388,000 | 792,000"),
    ("Jawa Timur", (2007000, 1234000, 814000), "Surabaya (Jawa Timur) | 2,007,000 | 1,234,000 | 814,000"),
    ("Bali", (2433000, 1754000, 1138000), "Denpasar (Bali) | 2,433,000 | 1,754,000 | 1,138,000"),
    ("Sulawesi Selatan", (1938000, 1423000, 745000), "Makassar (Sulawesi Selatan) | 1,938,000 | 1,423,000 | 745,000"),
    ("Jawa Barat", (2755000, 1366000, 735000), "Bandung (Jawa Barat) | 2,755,000 | 1,366,000 | 735,000"),
    ("Jawa Tengah", (2138000, 1286000, 810000), "Semarang (Jawa Tengah) | 2,138,000 | 1,286,000 | 810,000"),
    ("Sumatera Utara", (2195000, 1188000, 699000), "Medan (Sumatera Utara) | 2,195,000 | 1,188,000 | 699,000"),
]

# country, currency, symbol, meal (C,B,A), breakfast (C,B,A), hotel (C,B,A), transport (C,B,A), ceiling USD
INTL = [
    ("SG", "SGD", "S$", (75, 90, 110), (15, 15, 20), (250, 320, 400), (60, 60, 80), 410, "Singapore"),
    ("MY", "MYR", "RM", (180, 220, 260), (30, 30, 40), (450, 600, 800), (100, 100, 150), 270, "Malaysia"),
]

GRADES_CBA = ("C", "B", "A")


def _row(label: str, sym: str, vals: tuple) -> str:
    return f"{label} | " + " | ".join(f"{sym}{v}" for v in vals)


def build_rules() -> list[dict]:
    rules: list[dict] = []

    def add(key, rtype, params, clause, quote):
        rules.append({"rule_key": key, "rule_type": rtype, "params": params,
                      "clause_ref": clause, "source_quote": quote})

    for key, prov, out, inn, quote in DOMESTIC_PER_DIEM:
        add(f"per_diem.{key}", "per_diem",
            {"scope": "domestic", "province": prov, "out_of_town": out, "in_town": inn, "currency": "IDR"},
            "Appendix A", quote)

    for prov, (a, b, c), quote in DOMESTIC_HOTEL:
        for grade, amt in (("A", a), ("B", b), ("C", c)):
            add(f"hotel_cap.{prov.lower().replace(' ', '_')}.{grade}", "max_per_night",
                {"location": prov, "grade": grade, "amount": amt, "currency": "IDR"}, "Appendix B", quote)

    for country, cur, sym, meal, bfast, hotel, transport, ceiling, name in INTL:
        for i, grade in enumerate(GRADES_CBA):
            add(f"meal_per_diem.{country}.{grade}", "meal_per_diem_intl",
                {"country": country, "grade": grade, "amount": meal[i], "currency": cur,
                 "covers": ["lunch", "dinner"]},
                "Appendix E", _row("Meal per diem (lunch + dinner) / day", sym, meal))
            add(f"breakfast.{country}.{grade}", "breakfast_allowance",
                {"country": country, "grade": grade, "amount": bfast[i], "currency": cur,
                 "condition": "not_in_hotel_rate"},
                "Appendix E", _row("Breakfast allowance (only if not in hotel) / day", sym, bfast))
            add(f"hotel_cap.{country}.{grade}", "max_per_night",
                {"location": name, "grade": grade, "amount": hotel[i], "currency": cur},
                "Appendix E", _row("Hotel cap / night", sym, hotel))
            add(f"transport_cap.{country}.{grade}", "max_per_day",
                {"country": country, "category": "transport", "grade": grade, "amount": transport[i],
                 "currency": cur},
                "Appendix E", _row("Local transport cap / day", sym, transport))
        add(f"daily_ceiling.{country}", "daily_ceiling",
            {"country": country, "amount": ceiling, "currency": "USD"},
            "Appendix E", f"Daily ceiling, all-in (Section 7.7) | US${ceiling} | US${ceiling} | US${ceiling}")

    add("per_diem_reduction.multi_stop", "per_diem_reduction",
        {"trigger": "multi_stop_local_transport_actual", "percent": 60}, "4.4",
        "Multiple stops in one city: if local transport is claimed at actual cost, the per diem is reduced to 60%.")
    add("meal_provided_deduction", "meal_provided_deduction",
        {"meals": ["lunch", "dinner"], "percent_each": 25}, "4.5",
        "It is reduced by 25% for each lunch or dinner provided by a host, conference or event.")
    add("blocked_items", "blocked_item",
        {"keywords": ["alcohol", "beer", "wine", "liquor", "whisky", "vodka", "soju", "sake", "bir",
                      "minibar", "traffic fine", "parking fine", "room upgrade", "loyalty fee"],
         "action": "flag"}, "3.5",
        "Non-reimbursable expenses: personal items, alcohol, traffic and parking fines, minibar, in-room "
        "entertainment, family expenses, class or room upgrades not pre-approved, and loyalty-program fees.")
    add("receipt_threshold", "receipt_threshold", {"amount": 100000, "currency": "IDR"}, "3.2",
        "Receipts: an itemized receipt or invoice is required for every expense ≥ IDR 100,000 "
        "(or its foreign-currency equivalent).")
    add("approval_threshold", "approval_threshold",
        {"amount": 10000000, "currency": "IDR", "extra_step": "division_head", "or_international": True}, "3.4",
        "Approval chain: direct manager → Division Head (only for claims > IDR 10,000,000 equivalent or with an "
        "international destination) → Finance Officer (final review and approval).")
    add("submission_deadline", "submission_deadline", {"months_after_start": 1, "days_after_end": 14}, "3.1",
        "Submission deadline: travel claims must be submitted by whichever is later: 1 calendar month after the "
        "trip start date, or 14 days after the trip end date")
    add("claim_limits", "claim_limits",
        {"max_receipts": 10, "max_file_bytes": 1048576, "types": ["jpg", "png", "pdf"]}, "3.8",
        "Receipts per claim: a single claim may contain up to 10 receipts, each a JPG, PNG or PDF file of no "
        "more than 1 MB.")
    add("pax_requirement", "pax_requirement",
        {"min_pax_for_details": 2, "required_fields": ["name", "department"]}, "3.9",
        "If a claim covers more than 1 pax, the name and department of each pax must be listed, and shared "
        "receipts must show each person's share.")
    add("data_allowance.A", "data_allowance", {"grade": "A", "amount": 400000, "currency": "IDR", "period": "month"},
        "8.2", "Caps (Appendix D): Grade A: IDR 400,000/month. Grades B and C: IDR 200,000/month.")
    for g in ("B", "C"):
        add(f"data_allowance.{g}", "data_allowance",
            {"grade": g, "amount": 200000, "currency": "IDR", "period": "month"},
            "8.2", "Caps (Appendix D): Grade A: IDR 400,000/month. Grades B and C: IDR 200,000/month.")
    add("fx_source", "fx_source",
        {"provider": "frankfurter", "date_basis": "receipt_date", "fallback": "previous_published"}, "9.2",
        "Exchange-rate source: the Frankfurter API reference rate for the receipt date. If no rate is published "
        "for that date (weekend or holiday), the most recent earlier published rate is used.")
    for r in rules:  # same keys the converter produces, so diffs line up
        r["rule_key"] = canonical_key(r["rule_type"], r["params"])
    return rules
