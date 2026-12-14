"""Real loopback HTTP scenarios against explicitly synthetic supplier servers."""

import asyncio
import json
import socket
from contextlib import AsyncExitStack, asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse, StreamingResponse

from supplylens.api import create_app
from supplylens.transport import make_client


def verify(condition, message):
    if not condition:
        raise RuntimeError(message)


@asynccontextmanager
async def serve(app):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                access_log=False,
                log_level="critical",
                http="h11",
                ws="none",
                timeout_graceful_shutdown=2,
            )
        )
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            deadline = asyncio.get_running_loop().time() + 5
            while not server.started:
                verify(
                    not task.done() and asyncio.get_running_loop().time() < deadline,
                    "Demo server startup failed",
                )
                await asyncio.sleep(0.01)
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            try:
                await asyncio.wait_for(asyncio.shield(task), 5)
            except TimeoutError:
                server.force_exit = True
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                raise RuntimeError("Demo server shutdown exceeded its bound") from None


class Supplier:
    def __init__(self, price):
        self.mode, self.calls, self.price = "gate", 0, price
        self.gate = asyncio.Event()
        self.active_streams = 0
        self.app = FastAPI()
        self.app.get("/offers/{sku}")(self.offer)

    async def offer(self, sku: str):
        self.calls += 1
        if self.mode == "gate":
            await self.gate.wait()
        if self.mode == "fail":
            return JSONResponse({"synthetic": "failure"}, status_code=500)
        if self.mode == "missing":
            return JSONResponse({"synthetic": "absent"}, status_code=404)
        body = {"sku": sku, "currency": "USD", "price_cents": self.price, "stock": 8}
        if self.mode == "malformed":
            return body | {"stock": True}
        if self.mode == "drip":

            async def chunks():
                self.active_streams += 1
                try:
                    for byte in json.dumps(body).encode():
                        yield bytes([byte])
                        await asyncio.sleep(0.05)
                finally:
                    self.active_streams -= 1

            return StreamingResponse(chunks(), media_type="application/json")
        return body


async def request(client, base, path, expected=200):
    response = await client.get(base + path, timeout=5)
    verify(response.status_code == expected, f"Unexpected demo HTTP status: {response.status_code}")
    data = response.json()
    encoded = json.dumps(data)
    verify("stored_at" not in encoded and "http://" not in encoded, "Private metadata in response")
    return data


async def wait_until(operation, predicate):
    deadline = asyncio.get_running_loop().time() + 5
    while True:
        result = await operation()
        if predicate(result):
            return result
        verify(asyncio.get_running_loop().time() < deadline, "Demo condition deadline exceeded")
        await asyncio.sleep(0.01)


async def run_demo():
    alpha, beta = Supplier(125), Supplier(140)
    tasks = []
    async with AsyncExitStack() as stack:
        alpha_url = await stack.enter_async_context(serve(alpha.app))
        beta_url = await stack.enter_async_context(serve(beta.app))
        api_url = await stack.enter_async_context(serve(create_app(alpha=alpha_url, beta=beta_url)))
        async with make_client() as client:

            async def metrics():
                return await request(client, api_url, "/v1/metrics")

            try:
                tasks = [
                    asyncio.create_task(request(client, api_url, "/v1/offers/BULK-1"))
                    for _ in range(12)
                ]
                await wait_until(metrics, lambda m: all(s["waiters"] == 12 for s in m.values()))
                alpha.gate.set()
                beta.gate.set()
                burst = await asyncio.gather(*tasks)
                verify(alpha.calls == beta.calls == 1, "Burst was not coalesced")
                verify(all(not body["degraded"] for body in burst), "Burst was degraded")
                burst_counts = {"alpha": alpha.calls, "beta": beta.calls}
                total = alpha.calls + beta.calls
                warm = await request(client, api_url, "/v1/offers/BULK-1")
                verify(all(r["status"] == "cached" for r in warm["offers"]), "Warm cache missed")
                warm_extra = alpha.calls + beta.calls - total
                verify(warm_extra == 0, "Warm cache contacted a supplier")

                alpha.mode, beta.mode = "healthy", "fail"
                # Wait for the default one-second freshness TTL, using real monotonic time.
                await asyncio.sleep(1.05)
                before_failure = beta.calls
                for _ in range(3):
                    body = await request(client, api_url, "/v1/offers/BULK-1")
                    verify(body["offers"][1]["status"] == "stale", "Missing stale fallback")
                failure_refreshes = beta.calls - before_failure
                verify(failure_refreshes == 3, "Unexpected failure refresh count")
                verify((await metrics())["beta"]["breaker"] == "open", "Circuit did not open")
                before_open = beta.calls
                body = await request(client, api_url, "/v1/offers/BULK-1")
                verify(body["offers"][1]["error"] == "circuit_open", "Open circuit not visible")
                open_extra = beta.calls - before_open
                verify(open_extra == 0, "Open circuit contacted supplier")

                alpha.mode = "fail"
                await request(client, api_url, "/v1/offers/OUTAGE-1", 503)
                alpha.mode = beta.mode = "healthy"
                # Wait for the default two-second cooldown; the next request performs the probe.
                await asyncio.sleep(2.05)
                recovered = await request(client, api_url, "/v1/offers/RECOVERY-1")
                verify(all(r["status"] == "fresh" for r in recovered["offers"]), "Recovery failed")
                recovered_state = (await metrics())["beta"]["breaker"]
                verify(recovered_state == "closed", "Probe did not close the circuit")

                beta.mode = "malformed"
                malformed = await request(client, api_url, "/v1/offers/MALFORMED-1")
                malformed_error = malformed["offers"][1]["error"]
                verify(malformed_error == "upstream_invalid", "Malformed offer accepted")
                beta.mode = "drip"
                slow = await request(client, api_url, "/v1/offers/SLOW-1")
                slow_error = slow["offers"][1]["error"]
                verify(slow_error == "timeout", "Slow stream exceeded deadline")
                beta.mode = "missing"
                absence = await request(client, api_url, "/v1/offers/BULK-1")
                verify(absence["offers"][1]["status"] == "not_found", "404 kept old offer")
                alpha.mode = "missing"
                await request(client, api_url, "/v1/offers/MISSING-1", 404)
                await request(client, api_url, "/v1/offers/lowercase", 422)
                stats = await metrics()
                active = sum(s["inflight"] for s in stats.values())
                verify(active == 0, "Refresh task leaked")
                result = {
                    "concurrent_callers": 12,
                    "burst_upstream_requests": burst_counts,
                    "warm_cache_additional_requests": warm_extra,
                    "beta_failure_refreshes": failure_refreshes,
                    "open_circuit_additional_requests": open_extra,
                    "recovered_breaker": recovered_state,
                    "total_outage_status": 503,
                    "malformed_error": malformed_error,
                    "slow_error": slow_error,
                    "authoritative_absence": "not_found",
                    "all_missing_status": 404,
                    "invalid_sku_status": 422,
                    "final_active_refreshes": active,
                }
            finally:
                alpha.gate.set()
                beta.gate.set()
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    verify(alpha.active_streams == beta.active_streams == 0, "Supplier stream leaked")
    return result


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run_demo()), indent=2, sort_keys=True))
