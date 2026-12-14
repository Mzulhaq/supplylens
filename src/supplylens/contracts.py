"""Small, immutable supplier contracts and redacted error classifications."""

import json
import re
from dataclasses import asdict, dataclass, field
from urllib.parse import urlsplit

import httpx2 as httpx


class SourceFailure(Exception):
    def __init__(self, code):
        if code not in {"timeout", "transport", "upstream_status", "upstream_invalid"}:
            raise ValueError("invalid_failure_code")
        super().__init__(code)
        self.code = code


def sku_value(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{0,31}", value):
        raise ValueError("invalid_sku")
    return value


def origin(value):
    try:
        if not isinstance(value, str) or len(value) > 2048 or any(c.isspace() for c in value):
            raise ValueError
        parts = urlsplit(value)
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.path not in {"", "/"}
            or "?" in value
            or "#" in value
            or (parts.port is not None and not 1 <= parts.port <= 65535)
            or (parts.scheme == "http" and parts.hostname not in {"127.0.0.1", "::1"})
        ):
            raise ValueError
        return str(httpx.URL(value)).rstrip("/")
    except (ValueError, TypeError, httpx.InvalidURL):
        raise ValueError("invalid_origin") from None


@dataclass(frozen=True)
class Offer:
    sku: str
    currency: str
    price_cents: int
    stock: int


@dataclass(frozen=True)
class Result:
    status: str
    offer: Offer | None = None
    age_ms: int | None = None
    error: str | None = None
    stored_at: float | None = field(default=None, repr=False, compare=False)

    def public(self, source):
        return {
            "source": source,
            "status": self.status,
            "offer": asdict(self.offer) if self.offer is not None else None,
            "age_ms": self.age_ms,
            "error": self.error,
        }


def _pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError
        value[key] = item
    return value


def _constant(value):
    raise ValueError


def parse_offer(body, sku):
    try:
        if len(body) > 8192:
            raise ValueError
        value = json.loads(body.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_constant)
        if not isinstance(value, dict) or set(value) != {"sku", "currency", "price_cents", "stock"}:
            raise ValueError
        if value["sku"] != sku or value["currency"] != "USD":
            raise ValueError
        for key, maximum in (("price_cents", 100_000_000), ("stock", 1_000_000)):
            if type(value[key]) is not int or not 0 <= value[key] <= maximum:
                raise ValueError
        return Offer(**value)
    except (ValueError, UnicodeError, RecursionError):
        raise SourceFailure("upstream_invalid") from None
