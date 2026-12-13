"""Deterministic policy evaluation (PRD §8.2). The model never decides policy outcomes.

All findings are warnings for approvers (policy §12.3), except where noted.
"""
from __future__ import annotations

import calendar
import re
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Callable

from .places import COUNTRY_CURRENCY, PLACES

Convert = Callable[[Decimal, str, str, str], Decimal]  # (amount, on, from, to) -> amount


def add_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def deadline(trip_start: date, trip_end: date, months_after_start: int, days_after_end: int) -> date:
    return max(add_months(trip_start, months_after_start), trip_end + timedelta(days=days_after_end))


def _rules(rules: list[dict], rtype: str) -> list[dict]:
    return [r for r in rules if r["rule_type"] == rtype and r.get("active", True)]


def _flag(rule: dict, receipt_id: str | None, message: str, ftype: str = "policy_violation") -> dict:
    return {"type": ftype, "receipt_id": receipt_id, "field": None, "severity": "warning",
            "message": message, "rule_id": rule.get("id"), "clause_ref": rule.get("clause_ref")}


def receipt_place(receipt: dict, destinations: list[str]) -> dict | None:
    """Where a receipt was spent: the only destination, or the destination matching its currency."""
    places = [PLACES[d] | {"key": d} for d in destinations if d in PLACES]
    away = [p for p in places if not p.get("home")] or places
    if len(away) == 1:
        return away[0]
    cur = receipt.get("currency")
    matches = [p for p in away if COUNTRY_CURRENCY.get(p["country"]) == cur]
    return matches[0] if len(matches) == 1 else None


def _fmt(amount: Decimal, cur: str) -> str:
    return f"{cur} {amount:,.2f}".replace(".00", "")


def evaluate(claim: dict, grade: str, receipts: list[dict], rules: list[dict], convert: Convert,
             today: date | None = None) -> list[dict]:
    """claim: {trip_start, trip_end, destinations}; receipts: [{id, category, date, total, currency,
    merchant, texts:[line item descriptions]}] with total as Decimal. Returns flag dicts."""
    today = today or date.today()
    flags: list[dict] = []
    ts, te = date.fromisoformat(str(claim["trip_start"])), date.fromisoformat(str(claim["trip_end"]))
    nights = max(1, (te - ts).days)
    valid = [r for r in receipts if r.get("total") is not None and r.get("date") and r.get("currency")]

    # §3.1 submission deadline
    for rule in _rules(rules, "submission_deadline"):
        p = rule["params"]
        dl = deadline(ts, te, p["months_after_start"], p["days_after_end"])
        if today > dl:
            flags.append(_flag(rule, None, f"Claim is late (deadline was {dl.isoformat()}). "
                                           "Finance Manager approval is required (§3.1).", "late_claim"))

    # §3.5 blocked items (word match on merchant and line items, English and original text)
    for rule in _rules(rules, "blocked_item"):
        words = [w.lower() for w in rule["params"]["keywords"]]
        for r in receipts:
            text = " ".join([r.get("merchant") or ""] + list(r.get("texts") or [])).lower()
            hits = [w for w in words if re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", text)]
            if hits:
                flags.append(_flag(rule, r["id"], f"Possible non-reimbursable item: {', '.join(sorted(set(hits)))} (§3.5)."))

    def safe_convert(amount, on, frm, to):
        try:
            return convert(amount, on, frm, to)
        except Exception:  # noqa: BLE001 - FX problems are flagged elsewhere; skip this check
            return None

    # Hotel caps (§5.1, Appendix B / E): cap × nights, compared in the rule currency
    caps = _rules(rules, "max_per_night")
    for r in valid:
        if r.get("category") != "lodging":
            continue
        place = receipt_place(r, claim["destinations"])
        if not place:
            continue
        loc_names = {place.get("province"), place["label"], {"SG": "Singapore", "MY": "Malaysia"}.get(place["country"])}
        rule = next((c for c in caps if c["params"]["grade"] == grade and c["params"]["location"] in loc_names), None)
        if not rule:
            continue
        cap = Decimal(str(rule["params"]["amount"])) * nights
        amt = safe_convert(r["total"], r["date"], r["currency"], rule["params"]["currency"])
        if amt is not None and amt > cap:
            flags.append(_flag(rule, r["id"], f"Hotel {_fmt(amt, rule['params']['currency'])} is above the cap of "
                                              f"{_fmt(cap, rule['params']['currency'])} for {nights} night(s) "
                                              f"({rule['clause_ref']})."))

    # Daily groupings by place
    by_day: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in valid:
        place = receipt_place(r, claim["destinations"])
        if place:
            by_day[(place["key"], r["date"])].append(r)

    for (pkey, day), items in by_day.items():
        place = PLACES[pkey]
        meals = [r for r in items if r.get("category") == "meals"]
        if place["country"] == "ID":
            rule = next((x for x in _rules(rules, "per_diem") if x["params"]["province"] == place["province"]), None)
            allowance = None
            if rule:
                allowance = rule["params"]["in_town"] if place.get("home") else rule["params"]["out_of_town"]
            if rule and allowance and meals:
                total = _sum(meals, day, "IDR", safe_convert, per_person=True)
                if total is not None and total > Decimal(str(allowance)):
                    flags.append(_flag(rule, meals[0]["id"], f"Meals on {day} come to {_fmt(total, 'IDR')} per person, above the "
                                       f"daily allowance of {_fmt(Decimal(str(allowance)), 'IDR')} ({rule['clause_ref']})."))
            continue

        country, cur = place["country"], COUNTRY_CURRENCY[place["country"]]
        rule = next((x for x in _rules(rules, "meal_per_diem_intl")
                     if x["params"]["country"] == country and x["params"]["grade"] == grade), None)
        if rule and meals:
            total = _sum(meals, day, cur, safe_convert, per_person=True)
            lim = Decimal(str(rule["params"]["amount"]))
            if total is not None and total > lim:
                flags.append(_flag(rule, meals[0]["id"], f"Meals on {day} come to {_fmt(total, cur)} per person, above the "
                                                          f"{_fmt(lim, cur)} per diem (§7.2)."))
        rule = next((x for x in _rules(rules, "max_per_day") if x["params"]["country"] == country
                     and x["params"]["grade"] == grade and x["params"]["category"] == "transport"), None)
        transport = [r for r in items if r.get("category") == "transport"]
        if rule and transport:
            total = _sum(transport, day, cur, safe_convert)
            lim = Decimal(str(rule["params"]["amount"]))
            if total is not None and total > lim:
                flags.append(_flag(rule, transport[0]["id"], f"Local transport on {day} totals {_fmt(total, cur)}, "
                                                              f"above the daily cap of {_fmt(lim, cur)} (§7.4)."))
        rule = next((x for x in _rules(rules, "daily_ceiling") if x["params"]["country"] == country), None)
        if rule:
            parts = []
            for r in items:
                if r.get("category") not in ("meals", "lodging", "transport"):
                    continue
                amt = safe_convert(r["total"], r["date"], r["currency"], "USD")
                if amt is None:
                    parts = None
                    break
                if r.get("category") == "lodging":
                    amt = amt / nights
                elif r.get("category") == "meals":
                    amt = amt / max(1, int(r.get("pax_n") or 1))  # traveller's own share
                parts.append(amt)
            lim = Decimal(str(rule["params"]["amount"]))
            if parts and sum(parts) > lim:
                flags.append(_flag(rule, items[0]["id"], f"Spending on {day} is about {_fmt(sum(parts), 'USD')}, "
                                                          f"above the daily ceiling of {_fmt(lim, 'USD')} (§7.7)."))
    return flags


def _sum(items: list[dict], day: str, to: str, conv, per_person: bool = False) -> Decimal | None:
    """Daily sum. For meals the allowance is per person, so each receipt counts as total / pax on it."""
    total = Decimal(0)
    for r in items:
        amt = conv(r["total"], day, r["currency"], to)
        if amt is None:
            return None
        total += amt / max(1, int(r.get("pax_n") or 1)) if per_person else amt
    return total
