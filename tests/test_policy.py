import asyncio

import pytest

from supplylens.contracts import Offer, SourceFailure
from supplylens.policy import Policy, SourcePolicy
from supplylens.service import Service


class Clock:
    value = 0.0

    def __call__(self):
        return self.value


def test_fresh_boundary_stale_failure_age_and_expiry():
    async def run():
        clock, calls = Clock(), []

        async def fetch(sku):
            calls.append(sku)
            if len(calls) > 1:
                raise SourceFailure("timeout")
            return Offer(sku, "USD", 125, 8)

        source = SourcePolicy(fetch, clock=clock)
        assert (await source.get("A")).status == "fresh"
        clock.value = 0.999
        assert (await source.get("A")).status == "cached" and len(calls) == 1
        clock.value = 1
        stale = await source.get("A")
        assert (stale.status, stale.age_ms, stale.error) == ("stale", 1000, "timeout")
        clock.value = 10.999
        assert (await source.get("A")).status == "stale"
        clock.value = 11
        assert (await source.get("A")).status == "unavailable"
        await source.aclose()

    asyncio.run(run())


def test_authoritative_absence_invalidates_old_offer():
    async def run():
        clock, calls = Clock(), []

        async def fetch(sku):
            calls.append(sku)
            if len(calls) == 1:
                return Offer(sku, "USD", 125, 8)
            if len(calls) == 2:
                return None
            raise SourceFailure("transport")

        source = SourcePolicy(fetch, clock=clock)
        await source.get("A")
        clock.value = 1
        assert (await source.get("A")).status == "not_found"
        assert (await source.get("A")).offer is None

    asyncio.run(run())


def test_bounded_lru_retains_recently_read_key():
    async def run():
        calls = []

        async def fetch(sku):
            calls.append(sku)
            return Offer(sku, "USD", 125, 8)

        source = SourcePolicy(fetch, policy=Policy(cache_size=2))
        for key in ("A", "B", "A", "C", "A", "B"):
            await source.get(key)
        assert calls == ["A", "B", "C", "B"]

    asyncio.run(run())


def test_twelve_callers_share_one_refresh_and_survive_one_cancellation():
    async def run():
        started, release = asyncio.Event(), asyncio.Event()
        calls = []

        async def fetch(sku):
            calls.append(sku)
            started.set()
            await release.wait()
            return Offer(sku, "USD", 125, 8)

        source = SourcePolicy(fetch)
        tasks = [asyncio.create_task(source.get("A")) for _ in range(12)]
        await started.wait()
        await asyncio.sleep(0)
        tasks[0].cancel()
        with pytest.raises(asyncio.CancelledError):
            await tasks[0]
        release.set()
        results = await asyncio.gather(*tasks[1:])
        assert all(r.offer == Offer("A", "USD", 125, 8) for r in results)
        assert calls == ["A"]

    asyncio.run(run())


def test_last_waiter_cancels_fetch_and_releases_key():
    async def run():
        started, stopped = asyncio.Event(), asyncio.Event()
        calls = []

        async def fetch(sku):
            calls.append(sku)
            if len(calls) == 1:
                started.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    stopped.set()
            return Offer(sku, "USD", 125, 8)

        source = SourcePolicy(fetch)
        task = asyncio.create_task(source.get("A"))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert stopped.is_set()
        assert (await source.get("A")).status == "fresh" and len(calls) == 2

    asyncio.run(run())


def test_shutdown_cancels_owned_work_and_rejects_new_work():
    async def run():
        started, stopped = asyncio.Event(), asyncio.Event()

        async def fetch(sku):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        source = SourcePolicy(fetch)
        task = asyncio.create_task(source.get("A"))
        await started.wait()
        await source.aclose()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert stopped.is_set()
        assert (await source.get("B")).error == "closed"

    asyncio.run(run())


@pytest.mark.parametrize(
    "kwargs",
    [
        {"cache_size": 0},
        {"cache_size": True},
        {"cache_size": 257},
        {"fresh_for": 0},
        {"fresh_for": float("nan")},
        {"stale_for": -1},
    ],
)
def test_invalid_policy_rejected(kwargs):
    with pytest.raises(ValueError):
        Policy(**kwargs)


@pytest.mark.parametrize("age,expected", [(10.5, 200), (11.1, 503)])
def test_aggregate_rechecks_stale_age_after_slower_source_finishes(age, expected):
    async def run():
        clock, failed = Clock(), asyncio.Event()
        calls = []

        async def alpha(sku):
            calls.append(sku)
            if len(calls) == 1:
                return Offer(sku, "USD", 125, 8)
            failed.set()
            raise SourceFailure("transport")

        async def beta(sku):
            await failed.wait()
            await asyncio.sleep(0)
            clock.value = age
            return None

        first = SourcePolicy(alpha, clock=clock)
        await first.get("A")
        clock.value = 10
        service = Service({"alpha": first, "beta": SourcePolicy(beta, clock=clock)})
        code, body = await service.offers("A")
        assert code == expected
        if expected == 200:
            assert body["offers"][0]["age_ms"] == 10500
        else:
            assert body["offers"][0]["offer"] is None
        assert "stored_at" not in str(body)
        await service.aclose()

    asyncio.run(run())


@pytest.mark.parametrize("replacement", [None, Offer("A", "USD", 225, 0)])
def test_aggregate_drops_old_snapshot_after_concurrent_absence_or_replacement(replacement):
    async def run():
        clock, release = Clock(), asyncio.Event()
        calls = []

        async def alpha(sku):
            calls.append(sku)
            if len(calls) == 1:
                return Offer(sku, "USD", 125, 8)
            if len(calls) == 2:
                raise SourceFailure("transport")
            return replacement

        async def beta(sku):
            await release.wait()
            return None

        first = SourcePolicy(alpha, clock=clock)
        await first.get("A")
        clock.value = 1
        service = Service({"alpha": first, "beta": SourcePolicy(beta, clock=clock)})
        task = asyncio.create_task(service.offers("A"))

        async def ready():
            while first.metrics()["counters"]["stale"] != 1 or first.metrics()["inflight"]:
                await asyncio.sleep(0)

        try:
            await asyncio.wait_for(ready(), 1)
            await first.get("A")
            release.set()
            code, body = await task
            assert code == 503
            assert body["offers"][0]["offer"] is None
            assert body["offers"][0]["error"] == "offer_invalidated"
        finally:
            release.set()
            await service.aclose()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(run())
