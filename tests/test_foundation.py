import asyncio
import json

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient

from supplylens.api import create_app
from supplylens.contracts import Offer, SourceFailure, origin, parse_offer, sku_value
from supplylens.service import Service
from supplylens.transport import HTTPSource

BODY = b'{"sku":"PEN-1","currency":"USD","price_cents":125,"stock":8}'


@pytest.mark.parametrize("sku", ["", "a", "A/B", "A?x=1", "-A", "A" * 33, "Ａ"])
def test_invalid_sku_rejected(sku):
    with pytest.raises(ValueError):
        sku_value(sku)


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "https://user:secret@example.com",
        "https://example.com/path",
        "https://example.com?",
        "https://example.com#",
        "https://example.com:0",
        "file:///tmp/x",
        " https://example.com",
        "https://example.com:bad",
    ],
)
def test_untrusted_origin_forms_rejected(url):
    with pytest.raises(ValueError):
        origin(url)


def test_valid_offer_and_origin():
    assert parse_offer(BODY, "PEN-1") == Offer("PEN-1", "USD", 125, 8)
    assert origin("http://127.0.0.1:9001/") == "http://127.0.0.1:9001"
    assert origin("https://example.com") == "https://example.com"


def test_client_invalid_hostname_is_rejected_at_startup():
    with pytest.raises(ValueError, match="invalid_origin"):
        create_app(alpha="https://☃.example")


@pytest.mark.parametrize(
    "body",
    [
        BODY.replace(b"125", b"true"),
        BODY.replace(b"125", b"-1"),
        BODY.replace(b"8}", b"1.5}"),
        BODY.replace(b"USD", b"EUR"),
        BODY.replace(b"PEN-1", b"PEN-2"),
        BODY[:-1] + b',"stock":9}',
        BODY[:-1] + b',"extra":1}',
        BODY.replace(b"125", b"NaN"),
        b"[]",
        b"\xff",
        b"{",
        b" " * 8193,
    ],
)
def test_invalid_upstream_offers_rejected(body):
    with pytest.raises(SourceFailure) as error:
        parse_offer(body, "PEN-1")
    assert error.value.code == "upstream_invalid"


class Stream(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk


@pytest.mark.parametrize(
    "status,headers,chunks,want",
    [
        (200, {"content-type": "application/json"}, [BODY], None),
        (404, {}, [], "not_found"),
        (302, {"location": "https://elsewhere.example"}, [], "upstream_status"),
        (500, {}, [], "upstream_status"),
        (200, {"content-type": "text/html"}, [BODY], "upstream_invalid"),
        (
            200,
            {"content-type": "application/json", "content-encoding": "gzip"},
            [BODY],
            "upstream_invalid",
        ),
        (200, {"content-type": "application/json"}, [b" " * 4096] * 3, "upstream_invalid"),
    ],
)
def test_stream_status_and_content_boundaries(status, headers, chunks, want):
    async def run():
        async def handle(request):
            assert request.url.path == "/offers/PEN-1"
            assert request.headers["accept-encoding"] == "identity"
            return httpx.Response(status, headers=headers, stream=Stream(chunks))

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            source = HTTPSource(client, "http://127.0.0.1:9001")
            if want not in (None, "not_found"):
                with pytest.raises(SourceFailure) as exc:
                    await source.fetch("PEN-1")
                assert exc.value.code == want
            else:
                result = await source.fetch("PEN-1")
                assert result == (None if want else Offer("PEN-1", "USD", 125, 8))

    asyncio.run(run())


def test_total_deadline_and_cancellation():
    async def run():
        async def slow(request):
            await asyncio.sleep(10)

        async with httpx.AsyncClient(transport=httpx.MockTransport(slow)) as client:
            source = HTTPSource(client, "http://127.0.0.1:9001", deadline=0.02)
            with pytest.raises(SourceFailure) as exc:
                await source.fetch("PEN-1")
            assert exc.value.code == "timeout"
            task = asyncio.create_task(source.fetch("PEN-1"))
            await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(run())


def test_fanout_is_concurrent_and_response_is_redacted():
    async def run():
        both_started, seen = asyncio.Event(), set()

        class Source:
            def __init__(self, name):
                self.name = name

            async def fetch(self, sku):
                seen.add(self.name)
                if len(seen) == 2:
                    both_started.set()
                await asyncio.wait_for(both_started.wait(), 1)
                if self.name == "beta":
                    raise SourceFailure("timeout")
                return Offer(sku, "USD", 125, 8)

        service = Service({name: Source(name) for name in ("alpha", "beta")})
        code, body = await service.offers("PEN-1")
        assert code == 200 and body["degraded"]
        assert [r["status"] for r in body["offers"]] == ["fresh", "unavailable"]
        assert body["offers"][1]["error"] == "timeout"

    asyncio.run(run())


@pytest.mark.parametrize("missing,want", [(True, 404), (False, 503)])
def test_public_api_absence_failure_and_invalid_sku(missing, want):
    class Source:
        async def fetch(self, sku):
            if missing:
                return None
            raise SourceFailure("transport")

    with TestClient(create_app(Service({"alpha": Source(), "beta": Source()}))) as client:
        assert client.get("/health").json() == {"status": "ok"}
        assert client.get("/v1/offers/bad").status_code == 422
        response = client.get("/v1/offers/PEN-1")
        assert response.status_code == want
        assert response.headers["cache-control"] == "no-store"
        assert "127.0.0.1" not in json.dumps(response.json())
