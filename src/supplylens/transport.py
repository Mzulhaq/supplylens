"""Cooperative whole-operation deadline and bounded, undecoded response bytes."""

import asyncio
import math
from http.cookiejar import CookieJar, DefaultCookiePolicy

import httpx2 as httpx

from supplylens.contracts import SourceFailure, origin, parse_offer, sku_value


class RejectCookies(DefaultCookiePolicy):
    def set_ok(self, cookie, request):
        return False


def make_client():
    return httpx.AsyncClient(
        trust_env=False,
        follow_redirects=False,
        cookies=CookieJar(policy=RejectCookies()),
        limits=httpx.Limits(max_connections=16, max_keepalive_connections=16),
    )


class HTTPSource:
    def __init__(self, client, base_url, deadline=0.5):
        if (
            type(deadline) not in (int, float)
            or not math.isfinite(deadline)
            or not 0 < deadline <= 5
        ):
            raise ValueError("invalid_deadline")
        self.client, self.origin, self.deadline = client, origin(base_url), deadline

    async def fetch(self, sku):
        sku_value(sku)
        try:
            async with asyncio.timeout(self.deadline):
                async with self.client.stream(
                    "GET",
                    self.origin + "/offers/" + sku,
                    headers={"Accept": "application/json", "Accept-Encoding": "identity"},
                    follow_redirects=False,
                    timeout=self.deadline,
                ) as response:
                    if response.status_code == 404:
                        return None
                    if response.status_code != 200:
                        raise SourceFailure("upstream_status")
                    if (
                        response.headers.get("content-type", "").split(";", 1)[0].lower()
                        != "application/json"
                        or response.headers.get("content-encoding", "identity").lower()
                        != "identity"
                    ):
                        raise SourceFailure("upstream_invalid")
                    data = bytearray()
                    async for chunk in response.aiter_raw():
                        if len(data) + len(chunk) > 8192:
                            raise SourceFailure("upstream_invalid")
                        data.extend(chunk)
                    return parse_offer(data, sku)
        except (TimeoutError, httpx.TimeoutException):
            raise SourceFailure("timeout") from None
        except httpx.HTTPError:
            raise SourceFailure("transport") from None
