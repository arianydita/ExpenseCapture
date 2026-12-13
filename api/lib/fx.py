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
        if quote not in data["rates"]:
            raise FxUnavailable(f"No {base}/{quote} rate published")
        return Decimal(str(data["rates"][quote])), data["date"]
    rows = data if isinstance(data, list) else data.get("data", []) if isinstance(data, dict) else []
    for row in rows:
        if row.get("quote") == quote and row.get("base", base) == base:
            return Decimal(str(row["rate"])), row["date"]
    raise FxUnavailable(f"No {base}/{quote} rate published")


class Fx:
    def __init__(self, base_url: str, cache_get: CacheGet | None = None, cache_put: CachePut | None = None,
                 http: httpx.Client | None = None, today: Callable[[], date] = date.today):
        self.base_url = base_url.rstrip("/")
        self.cache_get, self.cache_put = cache_get, cache_put
        self.http = http or httpx.Client(timeout=10)
        self.today = today
        self._memo: dict[tuple[str, str, str], tuple[Decimal, str]] = {}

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
        try:
            if "/v2" in self.base_url:
                r = self.http.get(f"{self.base_url}/rates", params={"date": on, "base": base, "quotes": quote})
            else:
                r = self.http.get(f"{self.base_url}/{on}", params={"from": base, "to": quote})
        except httpx.HTTPError as e:
            raise FxUnavailable("Exchange-rate service unreachable") from e
        if r.status_code != 200:
            raise FxUnavailable(f"Exchange-rate service returned {r.status_code}")
        rate, rate_date = parse_response(r.json(), base, quote)
        if rate <= 0:
            raise FxUnavailable("Invalid rate")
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
