import asyncio

import pytest

from supplylens.contracts import Offer, SourceFailure
from supplylens.policy import Policy, SourcePolicy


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
