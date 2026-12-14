import asyncio

import pytest

from supplylens.contracts import Offer, SourceFailure
from supplylens.policy import Policy, SourcePolicy


class Clock:
    value = 0.0

    def __call__(self):
        return self.value


def test_three_failures_open_then_one_successful_probe_recovers():
    async def run():
        clock, calls = Clock(), []

        async def fetch(sku):
            calls.append(sku)
            if len(calls) <= 3:
                raise SourceFailure("timeout")
            return Offer(sku, "USD", 10, 1)

        source = SourcePolicy(fetch, clock=clock)
        for _ in range(3):
            assert (await source.get("A")).error == "timeout"
        assert source.metrics()["breaker"] == "open"
        clock.value = 1.999
        assert (await source.get("A")).error == "circuit_open" and len(calls) == 3
        clock.value = 2
        assert (await source.get("A")).status == "fresh"
        assert source.metrics()["breaker"] == "closed"
        assert source.metrics()["consecutive_failures"] == 0

    asyncio.run(run())


@pytest.mark.parametrize("outcome", ["success", "not_found", "failure", "cancel"])
def test_half_open_is_exclusive_and_every_exit_releases_probe(outcome):
    async def run():
        clock, started, release = Clock(), asyncio.Event(), asyncio.Event()
        calls = []

        async def fetch(sku):
            calls.append(sku)
            if len(calls) == 1:
                raise SourceFailure("transport")
            started.set()
            await release.wait()
            if outcome == "failure":
                raise SourceFailure("upstream_invalid")
            return None if outcome == "not_found" else Offer(sku, "USD", 10, 1)

        source = SourcePolicy(fetch, Policy(failure_threshold=1), clock)
        await source.get("A")
        clock.value = 2
        probe = asyncio.create_task(source.get("B"))
        await started.wait()
        assert source.metrics()["breaker"] == "half_open"
        assert (await source.get("C")).error == "circuit_open"
        if outcome == "cancel":
            probe.cancel()
            with pytest.raises(asyncio.CancelledError):
                await probe
        else:
            release.set()
            await probe
        assert source.metrics()["breaker"] == (
            "open" if outcome in {"failure", "cancel"} else "closed"
        )
        assert source.metrics()["inflight"] == 0
        assert source.metrics()["counters"]["upstream_failures"] == (
            2 if outcome == "failure" else 1
        )
        assert calls == ["A", "B"]

    asyncio.run(run())


@pytest.mark.parametrize("late_failure", [False, True])
def test_old_generation_cannot_change_new_open_circuit(late_failure):
    async def run():
        started, release = asyncio.Event(), asyncio.Event()

        async def fetch(sku):
            if sku == "SLOW":
                started.set()
                await release.wait()
                if not late_failure:
                    return Offer(sku, "USD", 10, 1)
            raise SourceFailure("transport")

        source = SourcePolicy(fetch, Policy(failure_threshold=1))
        old = asyncio.create_task(source.get("SLOW"))
        await started.wait()
        await source.get("BAD")
        assert source.metrics()["breaker"] == "open"
        release.set()
        await old
        assert source.metrics()["breaker"] == "open"
        assert (await source.get("NEW")).error == "circuit_open"

    asyncio.run(run())


def test_default_flight_and_waiter_limits_fail_fast_without_upstream_failures():
    async def run():
        release, eight_started = asyncio.Event(), asyncio.Event()
        calls = []

        async def fetch(sku):
            calls.append(sku)
            if len(calls) == 8:
                eight_started.set()
            await release.wait()
            return Offer(sku, "USD", 10, 1)

        source = SourcePolicy(fetch)
        tasks = [asyncio.create_task(source.get(f"K{i}")) for i in range(8)]
        await eight_started.wait()
        joined = [asyncio.create_task(source.get("K0")) for _ in range(15)]
        await asyncio.sleep(0)
        assert (await asyncio.wait_for(source.get("K0"), 0.5)).error == "busy"
        assert (await asyncio.wait_for(source.get("OTHER"), 0.5)).error == "busy"
        stats = source.metrics()
        assert stats["inflight"] == 8 and stats["waiters"] == 23
        assert stats["counters"]["busy"] == 2
        assert stats["counters"]["upstream_failures"] == 0
        release.set()
        assert all(r.offer is not None for r in await asyncio.gather(*tasks, *joined))
        assert len(calls) == 8 and source.metrics()["inflight"] == 0
        assert "K0" not in str(source.metrics())

    asyncio.run(run())


def test_open_circuit_serves_eligible_stale_without_renewing_age():
    async def run():
        clock, calls = Clock(), []

        async def fetch(sku):
            calls.append(sku)
            if len(calls) > 1:
                raise SourceFailure("transport")
            return Offer(sku, "USD", 10, 1)

        source = SourcePolicy(fetch, Policy(failure_threshold=1, cooldown=20), clock)
        await source.get("A")
        clock.value = 1
        await source.get("A")
        clock.value = 10
        result = await source.get("A")
        assert (result.status, result.age_ms, result.error) == ("stale", 10000, "circuit_open")
        clock.value = 11
        assert (await source.get("A")).offer is None
        assert len(calls) == 2

    asyncio.run(run())


@pytest.mark.parametrize(
    "kwargs",
    [
        {"failure_threshold": 0},
        {"failure_threshold": True},
        {"cooldown": float("inf")},
        {"max_flights": 0},
        {"max_waiters": 0},
    ],
)
def test_invalid_resource_and_breaker_policy(kwargs):
    with pytest.raises(ValueError):
        Policy(**kwargs)


def test_cancelling_flight_remains_owned_and_counted_until_cleanup_finishes():
    async def run():
        started, cleaning, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def fetch(sku):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaning.set()
                await release.wait()

        source = SourcePolicy(fetch, Policy(max_flights=1))
        task = asyncio.create_task(source.get("A"))
        await started.wait()
        task.cancel()
        await cleaning.wait()
        try:
            assert source.metrics()["inflight"] == 1
            assert (await asyncio.wait_for(source.get("A"), 0.1)).error == "busy"
            assert (await asyncio.wait_for(source.get("B"), 0.1)).error == "busy"
            closer = asyncio.create_task(source.aclose())
            await asyncio.sleep(0)
            assert not closer.done()
            release.set()
            await closer
            assert source.metrics()["inflight"] == 0
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(run())
