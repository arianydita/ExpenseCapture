"""Unit tests for extraction post-processing, FX, duplicates, security and Q&A."""
from datetime import date
from decimal import Decimal

import httpx
import pytest

from api.lib.checks import find_duplicates
from api.lib.export import to_csv
from api.lib.extract import extract_receipt
from api.lib.fx import Fx, FxUnavailable, money, parse_response
from api.lib.llm_provider import LLMUnavailable
from api.lib.postprocess import calibrate, receipt_flags, totals_consistent, validate_field_value
from api.lib.qa import SpendFilter, answer, rule_parse
from api.lib.schemas import ReceiptExtraction
from api.lib.security import check_file, csv_safe, detect_type

TS, TE = date(2026, 11, 2), date(2026, 11, 5)


def f(v, c=0.95, src=None):
    return {"value": v, "confidence": c, "source_text": src or (None if v is None else str(v)), "reason": None}


def receipt_json(**over):
    base = {"merchant": f("Toast Box"), "date": f("2026-11-03"), "total": f(45.5), "currency": f("SGD"),
            "tax": f(None, 0.2), "category": f("meals"),
            "line_items": [{"description_en": "Kaya toast", "description_original": None, "amount": 20.5,
                            "confidence": 0.9},
                           {"description_en": "Fried rice", "description_original": "Nasi goreng", "amount": 25,
                            "confidence": 0.9}],
            "language": "en", "quality": {"is_readable": True, "issues": []}}
    base.update(over)
    return base


class FakeLLM:
    accepts_pdf = True
    name = "fake"

    def __init__(self, outputs):
        self.outputs, self.calls = list(outputs), 0

    def json(self, system, prompt, schema, file=None, mime=None):
        self.calls += 1
        out = self.outputs.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


# ---------- extraction ----------
def test_extraction_valid_and_calibrated_high():
    ex, raw = extract_receipt(FakeLLM([receipt_json()]), b"\xff\xd8\xff..", "jpg", "p")
    fields = calibrate(ex, TS, TE, ["SG"])
    assert fields["total"]["value"] == "45.5" and fields["total"]["level"] == "high"
    assert fields["tax"]["value"] is None  # tax not shown stays null, never 0


def test_extraction_retries_once_then_unreadable():
    llm = FakeLLM([{"bad": 1}, {"still": "bad"}])
    ex, raw = extract_receipt(llm, b"x", "png", "p")
    assert llm.calls == 2 and raw is None
    assert ex.total.value is None and ex.quality.is_readable is False


def test_extraction_provider_down_never_guesses():
    ex, _ = extract_receipt(FakeLLM([LLMUnavailable("quota")]), b"x", "jpg", "p")
    assert all(getattr(ex, k).value is None for k in ("merchant", "date", "total", "currency", "tax", "category"))


def test_bad_formats_become_null():
    ex = ReceiptExtraction.model_validate(receipt_json(date=f("03/11/2026"), currency=f("$"), category=f("food")))
    assert ex.date.value is None and ex.currency.value is None and ex.category.value == "other"


def test_calibration_caps_suspicious_values():
    ex = ReceiptExtraction.model_validate(receipt_json(date=f("2026-10-01"), currency=f("EUR"), total=f(99.0)))
    fields = calibrate(ex, TS, TE, ["SG"])
    assert fields["date"]["confidence"] <= 0.5 and fields["date"]["level"] == "low"     # outside trip
    assert fields["currency"]["confidence"] <= 0.5                                      # not a destination currency
    assert fields["total"]["confidence"] <= 0.5                                         # items don't add up


def test_totals_consistency_with_tax_added():
    assert totals_consistent(110, 10, [60, 40]) is True
    assert totals_consistent(100, None, [60, 40]) is True
    assert totals_consistent(150, None, [60, 40]) is False
    assert totals_consistent(100, None, []) is None


def test_receipt_flags_blockers_and_warnings():
    fields = {"merchant": {"value": None, "level": "low", "confirmed": False},
              "date": {"value": None, "level": "low", "confirmed": False},
              "total": {"value": "10", "level": "low", "confirmed": False},
              "currency": {"value": "SGD", "level": "high", "confirmed": False},
              "category": {"value": "meals", "level": "high", "confirmed": False}}
    fl = receipt_flags(fields, {"is_readable": False, "issues": ["blurry"]}, [])
    types = {(x["type"], x.get("field"), x["severity"]) for x in fl}
    assert ("missing_field", "date", "blocker") in types
    assert ("missing_field", "merchant", "warning") in types
    assert ("unreadable", None, "blocker") in types
    assert ("low_confidence", "total", "warning") in types
    fields["total"]["confirmed"] = True
    assert not any(x["type"] == "low_confidence" for x in receipt_flags(fields, {"is_readable": True}, []))


def test_field_edit_validation():
    assert validate_field_value("total", "1,250,000") == "1250000"
    assert validate_field_value("currency", "sgd") == "SGD"
    with pytest.raises(ValueError):
        validate_field_value("total", "-5")
    with pytest.raises(ValueError):
        validate_field_value("date", "31/12/2026")
    with pytest.raises(ValueError):
        validate_field_value("category", "drinks")


# ---------- FX ----------
def _fx(handler, today=date(2026, 12, 12), cache=None):
    store = cache if cache is not None else {}
    return Fx("https://api.frankfurter.app", lambda *k: store.get(k),
              lambda on, b, q, r, d: store.__setitem__((on, b, q), (r, d)),
              http=httpx.Client(transport=httpx.MockTransport(handler)), today=lambda: today), store


def test_fx_v1_weekend_uses_returned_date_and_decimal_rounding():
    def h(req):
        # old .app address is mapped to the documented v1 address, with base/symbols params
        assert req.url.host == "api.frankfurter.dev" and req.url.path == "/v1/2026-11-08"
        assert req.url.params["base"] == "SGD" and req.url.params["symbols"] == "IDR"
        return httpx.Response(200, json={"amount": 1.0, "base": "SGD", "date": "2026-11-06",
                                         "rates": {"IDR": 12270.4567}})
    fx, store = _fx(h)
    c = fx.convert(Decimal("45.50"), "2026-11-08", "SGD", "IDR")
    assert c["rate_date"] == "2026-11-06"                          # previous published rate
    assert c["converted_amount"] == Decimal("558305.78")           # 45.50 * 12270.4567, half-up
    assert ("2026-11-08", "SGD", "IDR") in store                   # cached


def test_fx_uses_cache_without_http():
    def h(req):
        raise AssertionError("should not call the API")
    fx, _ = _fx(h, cache={("2026-11-03", "MYR", "IDR"): (Decimal("3700"), "2026-11-03")})
    assert fx.convert(Decimal("10"), "2026-11-03", "MYR", "IDR")["converted_amount"] == Decimal("37000.00")


def test_fx_failures_fail_closed():
    fx, _ = _fx(lambda req: httpx.Response(503))
    with pytest.raises(FxUnavailable):
        fx.rate("2026-11-03", "SGD", "IDR")
    fx2, _ = _fx(lambda req: httpx.Response(200, json={"base": "SGD", "date": "2026-11-03", "rates": {}}))
    with pytest.raises(FxUnavailable):
        fx2.rate("2026-11-03", "SGD", "IDR")
    with pytest.raises(FxUnavailable):
        fx2.rate("2027-01-03", "SGD", "IDR")  # future date


def test_fx_same_currency_and_v2_parse():
    fx, _ = _fx(lambda req: httpx.Response(500))
    assert fx.rate("2026-11-03", "IDR", "IDR") == (Decimal(1), "2026-11-03")
    rate, d = parse_response([{"date": "2026-11-03", "base": "SGD", "quote": "IDR", "rate": 12270.1}], "SGD", "IDR")
    assert rate == Decimal("12270.1") and d == "2026-11-03"
    assert money(Decimal("1.005")) == Decimal("1.01")


def test_fx_falls_back_to_eur_cross_rate_for_myr_idr():
    """MYR->IDR: if the direct pair fails, compute EUR->IDR / EUR->MYR in code."""
    calls = []

    def h(req):
        calls.append(dict(req.url.params))
        if req.url.params.get("base") == "MYR":
            return httpx.Response(404, json={"message": "not found"})
        assert req.url.params["base"] == "EUR" and set(req.url.params["symbols"].split(",")) == {"MYR", "IDR"}
        return httpx.Response(200, json={"amount": 1.0, "base": "EUR", "date": "2026-12-03",
                                         "rates": {"MYR": 4.8, "IDR": 17760.0}})
    fx, _ = _fx(h)
    rate, d = fx.rate("2026-12-03", "MYR", "IDR")
    assert rate == Decimal("3700") and d == "2026-12-03" and len(calls) == 2
    assert fx.convert(Decimal("207.55"), "2026-12-03", "MYR", "IDR")["converted_amount"] == Decimal("767935.00")


def test_fx_falls_back_to_v2_and_reports_reasons():
    def h(req):
        if req.url.path.startswith("/v2"):
            assert req.url.params["quotes"] == "IDR" and req.url.params["date"] == "2026-12-03"
            return httpx.Response(200, json=[{"date": "2026-12-03", "base": "MYR", "quote": "IDR", "rate": 3701.5}])
        return httpx.Response(301)
    fx, _ = _fx(h)
    assert fx.rate("2026-12-03", "MYR", "IDR") == (Decimal("3701.5"), "2026-12-03")

    fx_bad, _ = _fx(lambda req: httpx.Response(503))
    with pytest.raises(FxUnavailable) as e:
        fx_bad.rate("2026-12-03", "MYR", "IDR")
    assert "HTTP 503" in str(e.value) and "MYR->IDR" in str(e.value)


def test_fx_rejects_response_for_wrong_base():
    """If a provider ignores the base parameter (returns EUR-based rates), never use that number."""
    def h(req):
        if req.url.params.get("base") == "MYR":
            return httpx.Response(200, json={"base": "EUR", "date": "2026-12-03", "rates": {"IDR": 17760.0}})
        return httpx.Response(503)
    fx, _ = _fx(h)
    with pytest.raises(FxUnavailable):
        fx.rate("2026-12-03", "MYR", "IDR")


# ---------- duplicates ----------
def test_duplicates_by_fields_file_and_image():
    rs = [{"id": "a", "sha256": "1", "phash": "ffff0000ffff0000", "merchant": "Toast Box!", "date": "2026-11-03", "total": "45.5"},
          {"id": "b", "sha256": "2", "phash": "0000ffff0000ffff", "merchant": "toast box", "date": "2026-11-03", "total": "45.5"},
          {"id": "c", "sha256": "3", "phash": "ffff0000ffff0001", "merchant": "Grab", "date": "2026-11-03", "total": "12"},
          {"id": "d", "sha256": "9", "phash": None, "merchant": "Hotel", "date": "2026-11-04", "total": "300"}]
    d = find_duplicates(rs)
    assert set(d["a"]) == {"b", "c"} and d["b"] == ["a"] and "d" not in d


# ---------- security ----------
def test_file_checks_fail_closed():
    assert detect_type(b"%PDF-1.7") == "pdf"
    with pytest.raises(ValueError):
        check_file(b"\x89PNG\r\n\x1a\n...", "jpg")          # content does not match declared type
    with pytest.raises(ValueError):
        check_file(b"\xff\xd8\xff" + b"0" * 1_048_576, "jpg")  # over 1 MB
    with pytest.raises(ValueError):
        check_file(b"MZ\x90\x00", "pdf")                     # executable renamed to .pdf
    check_file(b"\xff\xd8\xff\xe0data", "jpg")


def test_csv_formula_injection_escaped():
    assert csv_safe("=HYPERLINK(\"x\")").startswith("'=")
    assert csv_safe("+62 812") == "'+62 812" and csv_safe("Toast Box") == "Toast Box"
    claim = {"report_currency": "IDR"}
    rec = {"id": "r1", "fields": {"merchant": "=cmd|' /C calc'!A0", "total": "10"}, "conversions": {}, "flags": [],
           "shares": []}
    assert "'=cmd" in to_csv(claim, [rec]).decode("utf-8-sig")


# ---------- Q&A ----------
def test_rule_parse_travel_in_march():
    f_ = rule_parse("How much did we spend on travel in March?", date(2026, 12, 12))
    assert f_.template == "sum_spend" and f_.category == "transport"
    assert f_.date_from == date(2026, 3, 1) and f_.date_to == date(2026, 3, 31)


def test_answer_computed_in_code_with_receipt_links():
    facts = [{"receipt_id": "r1", "category": "transport", "receipt_date": "2026-03-04", "total_idr": "150000.50",
              "merchant": "Grab"},
             {"receipt_id": "r2", "category": "transport", "receipt_date": "2026-03-20", "total_idr": "49999.50",
              "merchant": "Blue Bird"},
             {"receipt_id": "r3", "category": "meals", "receipt_date": "2026-03-04", "total_idr": "90000",
              "merchant": "Warung"}]
    out = answer(SpendFilter(template="sum_spend", category="transport", date_from=date(2026, 3, 1),
                             date_to=date(2026, 3, 31)), facts)
    assert out["value"] == "200000.00" and out["receipt_ids"] == ["r1", "r2"]
    none = answer(SpendFilter(template="sum_spend", category="lodging"), facts)
    assert none["answer"] == "No matching receipts." and none["value"] is None
