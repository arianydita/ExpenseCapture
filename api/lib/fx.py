"""Exchange rates from the Frankfurter API (policy v1.3 §9). Maths in Decimal; the model never converts."""
from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable

import httpx


class FxUnavailable(Exception):
    pass


CacheGet = Callable[[str, str, str], tuple[Decimal, str] | None]
CachePut = Callable[[str, str, str, Decimal, str], None]


def parse_response(data, base: str, quote: str) -> tuple[Decimal, str]:
    """Accepts Frankfurter v1 ({base, date, rates:{QUOTE: x}}) and v2 (list of {date, base, quote, rate})."""
    if isinstance(data, dict) and "rates" in data:
        if data.get("base") not in (None, base):
            raise FxUnavailable(f"service returned {data.get('base')} rates instead of {base}")
        if quote not in data["rates"]:
            raise FxUnavailable(f"No {base}/{quote} rate published")
        return Decimal(str(data["rates"][quote])), data["date"]
    rows = data if isinstance(data, list) else data.get("data", []) if isinstance(data, dict) else []
    for row in rows:
        if row.get("quote") == quote and row.get("base", base) == base:
            return Decimal(str(row["rate"])), row["date"]
    raise FxUnavailable(f"No {base}/{quote} rate published")


DEFAULT_V1 = "https://api.frankfurter.dev/v1"
DEFAULT_V2 = "https://api.frankfurter.dev/v2"


def normalise_base_url(url: str) -> str:
    """Older docs used api.frankfurter.app; the documented v1 address is api.frankfurter.dev/v1."""
    url = (url or "").strip().rstrip("/")
    if not url or "frankfurter.app" in url:
        return DEFAULT_V1
    if url.endswith("frankfurter.dev"):
        return url + "/v1"
    return url


class Fx:
    def __init__(self, base_url: str, cache_get: CacheGet | None = None, cache_put: CachePut | None = None,
                 http: httpx.Client | None = None, today: Callable[[], date] = date.today):
        self.base_url = normalise_base_url(base_url)
        self.cache_get, self.cache_put = cache_get, cache_put
        self.http = http or httpx.Client(timeout=10, follow_redirects=True)
        self.today = today
        self._memo: dict[tuple[str, str, str], tuple[Decimal, str]] = {}

    # --- provider calls -------------------------------------------------
    def _get(self, url: str, params: dict):
        try:
            r = self.http.get(url, params=params)
        except httpx.HTTPError as e:
            raise FxUnavailable(f"service unreachable ({type(e).__name__})") from e
        if r.status_code != 200:
            raise FxUnavailable(f"service returned HTTP {r.status_code}")
        try:
            return r.json()
        except ValueError as e:
            raise FxUnavailable("service returned an unreadable response") from e

    def _v1_pair(self, on: str, base: str, quote: str) -> tuple[Decimal, str]:
        data = self._get(f"{self.base_url}/{on}", {"base": base, "symbols": quote})
        return parse_response(data, base, quote)

    def _v1_via_eur(self, on: str, base: str, quote: str) -> tuple[Decimal, str]:
        """ECB publishes every rate against EUR; cross rate = EUR->quote / EUR->base (computed here, not by AI)."""
        want = ",".join(c for c in (base, quote) if c != "EUR")
        data = self._get(f"{self.base_url}/{on}", {"base": "EUR", "symbols": want})
        rates = (data or {}).get("rates", {}) if isinstance(data, dict) else {}
        eb = Decimal(1) if base == "EUR" else Decimal(str(rates[base])) if base in rates else None
        eq = Decimal(1) if quote == "EUR" else Decimal(str(rates[quote])) if quote in rates else None
        if not eb or not eq:
            raise FxUnavailable(f"no EUR cross rate for {base}/{quote}")
        return (eq / eb).quantize(Decimal("0.000000000001")), data["date"]

    def _v2_pair(self, on: str, base: str, quote: str) -> tuple[Decimal, str]:
        data = self._get(f"{DEFAULT_V2}/rates", {"date": on, "base": base, "quotes": quote})
        return parse_response(data, base, quote)

    def rate(self, on: str, base: str, quote: str) -> tuple[Decimal, str]:
        """Rate for the receipt date. Weekend/holiday -> provider returns the previous published date."""
        if base == quote:
            return Decimal(1), on
        if date.fromisoformat(on) > self.today():
            raise FxUnavailable("Receipt date is in the future")
        key = (on, base, quote)
        if key in self._memo:
            return self._memo[key]
        if self.cache_get and (hit := self.cache_get(*key)):
            self._memo[key] = hit
            return hit
        reasons = []
        attempts = [self._v2_pair] if "/v2" in self.base_url else [self._v1_pair, self._v1_via_eur, self._v2_pair]
        for attempt in attempts:
            try:
                rate, rate_date = attempt(on, base, quote)
                if rate <= 0:
                    raise FxUnavailable("invalid rate")
                break
            except (FxUnavailable, KeyError, TypeError, ValueError, ArithmeticError) as e:
                reasons.append(str(e) or type(e).__name__)
        else:
            raise FxUnavailable(f"No {base}->{quote} rate for {on}: " + "; ".join(reasons))
        self._memo[key] = (rate, rate_date)
        if self.cache_put:
            self.cache_put(on, base, quote, rate, rate_date)
        return rate, rate_date

    def convert(self, amount: Decimal, on: str, base: str, quote: str) -> dict:
        rate, rate_date = self.rate(on, base, quote)
        return {"rate": rate, "rate_date": rate_date, "source": "frankfurter",
                "converted_amount": money(amount * rate)}


def money(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
