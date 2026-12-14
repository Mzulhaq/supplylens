import asyncio
import json
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread

import pytest
from fastapi.testclient import TestClient

from supplylens.api import create_app
from supplylens.contracts import SourceFailure
from supplylens.transport import HTTPSource, make_client


@contextmanager
def supplier():
    stopping = Event()
    received = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            received.append({"path": self.path, "cookie": self.headers.get("Cookie")})
            sku = self.path.rsplit("/", 1)[-1]
            body = json.dumps(
                {"sku": sku, "currency": "USD", "price_cents": 125, "stock": 8}
            ).encode()
            code = 404 if sku == "MISSING" else 200
            if sku == "REDIRECT":
                code = 302
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Set-Cookie", f"supplier_{sku}=synthetic; Path=/")
            if sku == "REDIRECT":
                self.send_header("Location", "/offers/GOOD")
            self.end_headers()
            try:
                if sku == "SLOW":
                    self.wfile.write(body[:4])
                    self.wfile.flush()
                    stopping.wait(0.3)
                    self.wfile.write(body[4:])
                elif sku == "DRIP":
                    for byte in body:
                        self.wfile.write(bytes([byte]))
                        self.wfile.flush()
                        if stopping.wait(0.01):
                            break
                elif sku == "LARGE":
                    self.wfile.write(b" " * 9000)
                elif sku == "DUP":
                    self.wfile.write(body[:-1] + b',"stock":9}')
                else:
                    self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = False
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", received
    finally:
        stopping.set()
        server.shutdown()
        server.server_close()
        thread.join(3)
        assert not thread.is_alive()


@pytest.mark.parametrize(
    "sku,expected",
    [
        ("SLOW", "timeout"),
        ("DRIP", "timeout"),
        ("LARGE", "upstream_invalid"),
        ("DUP", "upstream_invalid"),
        ("REDIRECT", "upstream_status"),
    ],
)
def test_real_stream_failure_is_bounded_and_connection_recovers(sku, expected):
    with supplier() as (url, received):

        async def run():
            async with make_client() as client:
                source = HTTPSource(client, url, deadline=0.05)
                with pytest.raises(SourceFailure) as exc:
                    await source.fetch(sku)
                assert exc.value.code == expected
                assert (await HTTPSource(client, url).fetch("GOOD")).stock == 8

        asyncio.run(run())
        assert [r["path"] for r in received] == [f"/offers/{sku}", "/offers/GOOD"]


def test_default_client_ignores_proxy_environment_and_supplier_cookies(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    with supplier() as (url, received):

        async def run():
            async with make_client() as client:
                source = HTTPSource(client, url)
                await source.fetch("A")
                await source.fetch("B")
                assert len(client.cookies) == 0

        asyncio.run(run())
        assert len(received) == 2 and all(not r["cookie"] for r in received)


def test_actual_upstreams_through_api_lifespan_and_metrics():
    with supplier() as (url, received), TestClient(create_app(alpha=url, beta=url)) as client:
        body = client.get("/v1/offers/GOOD").json()
        assert [r["status"] for r in body["offers"]] == ["fresh", "fresh"]
        cached = client.get("/v1/offers/GOOD").json()
        assert [r["status"] for r in cached["offers"]] == ["cached", "cached"]
        assert len(received) == 2
        metrics = client.get("/v1/metrics").json()
        assert all(m["counters"]["refreshes"] == 1 and m["inflight"] == 0 for m in metrics.values())
        assert "GOOD" not in str(metrics) and url not in str(metrics)
