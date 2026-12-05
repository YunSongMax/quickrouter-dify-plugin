from decimal import Decimal, InvalidOperation
from threading import Lock
from time import monotonic

import httpx


CATALOG_URL = "https://quickrouter.ai/api/model-pricing"
PRICE_UNIT = Decimal("0.000001")
ZERO = Decimal(0)


def _nonnegative_decimal(value: object) -> Decimal:
    result = Decimal(str(value))
    if not result.is_finite() or result < 0 or result and abs(result.adjusted()) > 30:
        raise ValueError("Invalid price or group multiplier.")
    return result or ZERO


def parse_catalog(data: dict) -> dict[str, dict[str, tuple[Decimal, Decimal, Decimal]]]:
    if not isinstance(data, dict) or data.get("success") is not True or not isinstance(data.get("catalog"), list):
        return {}
    catalog = {}
    for row in data["catalog"]:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not isinstance(row.get("groups"), list):
            continue
        groups = {}
        for group in row["groups"]:
            if not isinstance(group, dict) or not isinstance(group.get("group"), str) or not group["group"]:
                continue
            try:
                groups[group["group"]] = tuple(
                    _nonnegative_decimal(group[field]) for field in ("ratio", "inputUsd", "outputUsd")
                )
            except (InvalidOperation, KeyError, ValueError):
                continue
        if groups:
            catalog[row["id"]] = groups
    return catalog


class PricingCatalog:
    def __init__(self, ttl: float = 300, failure_ttl: float = 30):
        self.ttl = ttl
        self.failure_ttl = failure_ttl
        self._cache = ({}, 0.0)
        self._refresh_lock = Lock()

    def _prices(self):
        prices, expires = self._cache
        if monotonic() < expires:
            return prices
        if not self._refresh_lock.acquire(blocking=False):
            return {}
        try:
            prices, expires = self._cache
            if monotonic() < expires:
                return prices
            try:
                with httpx.Client(timeout=1.0, follow_redirects=False, trust_env=False) as client:
                    response = client.get(CATALOG_URL)
                    response.raise_for_status()
                    prices = parse_catalog(response.json(parse_float=Decimal))
            except (httpx.HTTPError, InvalidOperation, ValueError):
                prices = {}
            self._cache = prices, monotonic() + (self.ttl if prices else self.failure_ttl)
            return prices
        finally:
            self._refresh_lock.release()

    def rates(self, model: str, pricing_group: str | None = None) -> tuple[Decimal, Decimal] | None:
        groups = self._prices().get(model)
        if not groups:
            return None
        pricing_group = pricing_group.strip() if isinstance(pricing_group, str) else ""
        if pricing_group:
            selected = groups.get(pricing_group)
            return selected[1:] if selected else None
        selected = min(groups.items(), key=lambda item: (abs(item[1][0] - 1), item[0]))[1]
        return selected[1:]


catalog = PricingCatalog()


def usage_prices(model: str, pricing_group: str | None, prompt: int, completion: int) -> dict:
    rates = catalog.rates(model, pricing_group) if prompt or completion else None
    prompt_rate, completion_rate = rates or (ZERO, ZERO)
    unit = PRICE_UNIT if rates is not None else ZERO
    prompt_price, completion_price = prompt * prompt_rate * unit, completion * completion_rate * unit
    return {
        "prompt_unit_price": prompt_rate,
        "prompt_price_unit": unit,
        "prompt_price": prompt_price,
        "completion_unit_price": completion_rate,
        "completion_price_unit": unit,
        "completion_price": completion_price,
        "total_price": prompt_price + completion_price,
    }
