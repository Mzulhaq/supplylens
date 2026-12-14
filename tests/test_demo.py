import asyncio
import importlib.util
from pathlib import Path

import pytest


def load_demo():
    path = Path(__file__).resolve().parents[1] / "scripts/demo.py"
    spec = importlib.util.spec_from_file_location("supplylens_demo", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_real_http_failure_and_recovery_demo():
    result = asyncio.run(load_demo().run_demo())
    assert result == {
        "concurrent_callers": 12,
        "burst_upstream_requests": {"alpha": 1, "beta": 1},
        "warm_cache_additional_requests": 0,
        "beta_failure_refreshes": 3,
        "open_circuit_additional_requests": 0,
        "recovered_breaker": "closed",
        "total_outage_status": 503,
        "malformed_error": "upstream_invalid",
        "slow_error": "timeout",
        "authoritative_absence": "not_found",
        "all_missing_status": 404,
        "invalid_sku_status": 422,
        "final_active_refreshes": 0,
    }


def test_demo_failure_cleans_servers_clients_and_pending_callers(monkeypatch):
    module = load_demo()
    original = module.request

    async def fail_during_burst(client, base, path, expected=200):
        data = await original(client, base, path, expected)
        if path == "/v1/metrics" and any(s["waiters"] > 0 for s in data.values()):
            raise RuntimeError("synthetic demo control failure")
        return data

    monkeypatch.setattr(module, "request", fail_during_burst)

    async def run():
        before = asyncio.all_tasks()
        with pytest.raises(RuntimeError, match="synthetic demo control failure"):
            await module.run_demo()
        remaining = [task for task in asyncio.all_tasks() - before if not task.done()]
        assert remaining == []

    asyncio.run(run())


def test_demo_coalescing_check_tolerates_requests_still_in_transit(monkeypatch):
    module = load_demo()
    original = module.Supplier.offer

    async def delayed(self, sku: str):
        await asyncio.sleep(0.08)
        return await original(self, sku)

    monkeypatch.setattr(module.Supplier, "offer", delayed)
    result = asyncio.run(module.run_demo())
    assert result["burst_upstream_requests"] == {"alpha": 1, "beta": 1}
