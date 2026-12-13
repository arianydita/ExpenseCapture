"""Confidence calibration and receipt-level flags, computed in code (PRD §10 post-processing)."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from .places import COUNTRY_CURRENCY
from itertools import combinations

from .schemas import FIELDS, OPTIONAL_AMOUNTS, ReceiptExtraction

HIGH, MEDIUM = 0.85, 0.60
BLOCKER_FIELDS = ("date", "total", "currency")
WARN_FIELDS = ("merchant", "category")


def level(conf: float) -> str:
    return "high" if conf >= HIGH else "medium" if conf >= MEDIUM else "low"


def _dec(v) -> Decimal | None:
    if v is None:
        return None
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None


def totals_consistent(total, extras, items: list) -> bool | None:
    """None when there is nothing to compare. Each extra (tax, service, others) may already be inside the
    line items or added on top, so every combination is tried. `extras` may be one value or a list."""
    t = _dec(total)
    amounts = [_dec(i) for i in items if i is not None]
    if t is None or not amounts:
        return None
    s = sum((a for a in amounts if a is not None), Decimal(0))
    ex = [e for e in (_dec(x) for x in (extras if isinstance(extras, (list, tuple)) else [extras])) if e is not None]
    for n in range(len(ex) + 1):
        for combo in combinations(ex, n):
            if abs(s + sum(combo, Decimal(0)) - t) <= 1:
                return True
    return False


def _others(ex: ReceiptExtraction) -> tuple[str | None, float, str | None, str]:
    """Other charges (rounding, tourism tax, surcharges...) are listed by the model and summed HERE, in code."""
    charges = ex.other_charges
    if not charges:
        return None, 0.9, None, "No other charges shown"
    conf = min(float(c.confidence) for c in charges)
    src = "; ".join(f"{c.label or '?'}: {c.source_text or c.amount}" for c in charges)[:300]
    if any(c.amount is None for c in charges):
        return None, min(conf, 0.3), src, "A charge amount could not be read"
    total = sum((Decimal(str(c.amount)) for c in charges), Decimal(0))
    return format(total, "f"), conf, src, f"Sum of {len(charges)} printed charge line(s), added up in code"


def calibrate(ex: ReceiptExtraction, trip_start: date, trip_end: date, countries: list[str]) -> dict[str, dict]:
    """Model confidence is capped at 0.5 when an independent check fails."""
    fields: dict[str, dict] = {}
    allowed_cur = {COUNTRY_CURRENCY.get(c) for c in countries} | {"IDR"}
    extras = [ex.tax.value, ex.service.value, _others(ex)[0]]
    for name in FIELDS:
        if name == "others":
            value, conf, src, reason = _others(ex)
            if not ex.quality.is_readable:
                conf = min(conf, 0.5)
            fields[name] = {"ai_value": value, "value": value, "confidence": round(conf, 2), "level": level(conf),
                            "source_text": src, "reason": reason, "confirmed": False}
            continue
        f = getattr(ex, name)
        value = f.value
        conf = float(f.confidence) if value is not None else min(float(f.confidence), 0.3)
        if value is None and name in OPTIONAL_AMOUNTS and (f.reason or "").lower().startswith("not shown"):
            conf = max(conf, 0.9)  # "not printed" is a confident answer for optional amounts
        failed = False
        if value is not None:
            if name == "date":
                d = date.fromisoformat(value)
                failed = not (trip_start - timedelta(days=3) <= d <= trip_end + timedelta(days=3))
            elif name == "currency":
                failed = value not in allowed_cur
            elif name == "total":
                failed = value <= 0 or totals_consistent(
                    value, extras, [li.amount for li in ex.line_items]) is False
        if failed:
            conf = min(conf, 0.5)
        if not ex.quality.is_readable:
            conf = min(conf, 0.5)
        sval = None if value is None else (format(Decimal(str(value)), "f") if name in ("total",) + OPTIONAL_AMOUNTS else str(value))
        fields[name] = {"ai_value": sval, "value": sval, "confidence": round(conf, 2), "level": level(conf),
                        "source_text": f.source_text, "reason": f.reason, "confirmed": False}
    return fields


def receipt_flags(fields: dict[str, dict], quality: dict, line_amounts: list) -> list[dict]:
    """Flags from the CURRENT field values (re-run after every user edit)."""
    flags: list[dict] = []
    for name in BLOCKER_FIELDS + WARN_FIELDS:
        if fields.get(name, {}).get("value") in (None, ""):
            flags.append({"type": "missing_field", "field": name,
                          "severity": "blocker" if name in BLOCKER_FIELDS else "warning",
                          "message": f"{name.capitalize()} could not be read. Enter it from the receipt."})
    if not quality.get("is_readable", True):
        flags.append({"type": "unreadable", "field": None, "severity": "blocker",
                      "message": "Receipt is hard to read. Check every value against the image, then mark as checked."})
    elif quality.get("issues"):
        flags.append({"type": "unreadable", "field": None, "severity": "warning",
                      "message": "Image quality issues: " + ", ".join(quality["issues"]).replace("_", " ")})
    ok = totals_consistent(fields.get("total", {}).get("value"),
                           [fields.get(k, {}).get("value") for k in OPTIONAL_AMOUNTS], line_amounts)
    if ok is False:
        flags.append({"type": "total_mismatch", "field": "total", "severity": "warning",
                      "message": "Line items (plus tax) do not add up to the total."})
    for name, f in fields.items():
        if f.get("value") not in (None, "") and f.get("level") == "low" and not f.get("confirmed"):
            flags.append({"type": "low_confidence", "field": name, "severity": "warning",
                          "message": f"Low confidence for {name}. Confirm or correct it."})
    return flags


def validate_field_value(field: str, value: str | None) -> str | None:
    """Validation for user edits. Raises ValueError with a user-safe message."""
    if value is None or value.strip() == "":
        if field in OPTIONAL_AMOUNTS:
            return None
        raise ValueError(f"{field} cannot be empty")
    v = value.strip()
    if field == "date":
        date.fromisoformat(v)
        return v
    if field in ("total",) + OPTIONAL_AMOUNTS:
        d = _dec(v.replace(",", ""))
        if d is None or (d < 0 and field != "others"):  # others may be negative (rounding, discount)
            raise ValueError("Enter a positive number, e.g. 125000 or 45.50")
        return format(d, "f")
    if field == "currency":
        if len(v) != 3 or not v.isalpha():
            raise ValueError("Use a 3-letter currency code, e.g. IDR, SGD, MYR")
        return v.upper()
    if field == "category":
        if v not in ("meals", "lodging", "transport", "communication", "other"):
            raise ValueError("Unknown category")
        return v
    return v[:200]


def date_outside_trip(value: str | None, trip_start: date, trip_end: date) -> dict | None:
    """Blocker when a receipt is dated before the trip starts or after it ends. It cannot be dismissed:
    fix the date, change the trip dates, or remove the receipt."""
    if not value:
        return None
    try:
        d = date.fromisoformat(value)
    except ValueError:
        return None
    if d < trip_start:
        n = (trip_start - d).days
        msg = f"Receipt date {d.isoformat()} is {n} day(s) before the trip starts ({trip_start.isoformat()})."
    elif d > trip_end:
        n = (d - trip_end).days
        msg = f"Receipt date {d.isoformat()} is {n} day(s) after the trip ends ({trip_end.isoformat()})."
    else:
        return None
    return {"type": "date_outside_trip", "field": "date", "severity": "blocker",
            "message": msg + " Correct the date, change the trip dates (Edit details) if the trip was longer, "
                             "or remove the receipt."}
