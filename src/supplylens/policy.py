"""Per-source cache and task ownership, confined to one asyncio event loop."""

import asyncio
import math
import time
from collections import Counter, OrderedDict
from dataclasses import dataclass

from supplylens.contracts import Result, SourceFailure, sku_value


@dataclass(frozen=True)
class Policy:
    fresh_for: float = 1.0
    stale_for: float = 10.0
    cache_size: int = 64
    failure_threshold: int = 3
    cooldown: float = 2.0
    max_flights: int = 8
    max_waiters: int = 16

    def __post_init__(self):
        for value, low, high in (
            (self.fresh_for, 0.001, 60),
            (self.stale_for, 0, 3600),
            (self.cooldown, 0.01, 60),
        ):
            if (
                type(value) not in (int, float)
                or not math.isfinite(value)
                or not low <= value <= high
            ):
                raise ValueError("invalid_policy")
        for value, maximum in (
            (self.cache_size, 256),
            (self.failure_threshold, 20),
            (self.max_flights, 32),
            (self.max_waiters, 64),
        ):
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError("invalid_policy")


@dataclass
class Flight:
    task: asyncio.Task
    token: tuple[int, bool]
    waiters: int = 0
    draining: bool = False


class SourcePolicy:
    def __init__(self, fetch, policy=None, clock=time.monotonic):
        self.fetch = fetch
        self.policy = policy or Policy()
        self.clock = clock
        self.cache = OrderedDict()
        self.flights = {}
        self.closed = False
        self.breaker = "closed"
        self.generation = 0
        self.failures = 0
        self.opened_at = 0.0
        self.counts = Counter(
            dict.fromkeys(
                (
                    "fresh",
                    "cached",
                    "stale",
                    "unavailable",
                    "not_found",
                    "refreshes",
                    "coalesced",
                    "busy",
                    "circuit_open",
                    "upstream_failures",
                    "cancelled_refreshes",
                    "freshness_expired",
                    "offer_invalidated",
                ),
                0,
            )
        )

    def metrics(self):
        return {
            "breaker": self.breaker,
            "consecutive_failures": self.failures,
            "cache_entries": len(self.cache),
            "inflight": len(self.flights),
            "waiters": sum(f.waiters for f in self.flights.values()),
            "counters": dict(self.counts),
        }

    def _record(self, result):
        self.counts[result.status] += 1
        return result

    def finalize(self, result):
        if result.offer is None or result.stored_at is None:
            return result
        current = self.cache.get(result.offer.sku)
        if current is None or current[0] is not result.offer or current[1] != result.stored_at:
            self.counts["offer_invalidated"] += 1
            return Result("unavailable", error="offer_invalidated")
        age = max(0, self.clock() - result.stored_at)
        limit = self.policy.fresh_for
        if result.status == "stale":
            limit += self.policy.stale_for
        if age >= limit:
            self.counts["freshness_expired"] += 1
            return Result("unavailable", error="freshness_expired")
        return Result(result.status, result.offer, int(age * 1000), result.error, result.stored_at)

    def _retire(self, sku, flight):
        if flight.task.done() and flight.waiters == 0:
            if self.flights.get(sku) is flight:
                del self.flights[sku]
            if not flight.task.cancelled():
                flight.task.exception()  # Observe errors even if every waiter disconnected.

    def _drain(self, flight):
        if not flight.task.done() and not flight.draining:
            flight.draining = True
            self._finish(flight.token, "cancelled")
            flight.task.cancel()

    def _admit(self):
        if self.breaker == "closed":
            return self.generation, False
        if self.breaker == "open" and self.clock() - self.opened_at >= self.policy.cooldown:
            self.breaker = "half_open"
            return self.generation, True
        return None

    def _open(self):
        self.breaker = "open"
        self.opened_at = self.clock()
        self.generation += 1

    def _finish(self, token, outcome):
        generation, probe = token
        if generation != self.generation:
            return
        if probe:
            if outcome == "success":
                self.breaker, self.failures = "closed", 0
                self.generation += 1
            else:
                self._open()
        elif self.breaker == "closed":
            if outcome == "success":
                self.failures = 0
            elif outcome == "failure":
                self.failures += 1
                if self.failures >= self.policy.failure_threshold:
                    self._open()

    def _cached(self, sku, error=None):
        entry = self.cache.get(sku)
        if entry is None:
            return None
        offer, stored_at = entry
        age = max(0, self.clock() - stored_at)
        fresh = age < self.policy.fresh_for
        if fresh or (error is not None and age < self.policy.fresh_for + self.policy.stale_for):
            self.cache.move_to_end(sku)
            return Result("cached" if fresh else "stale", offer, int(age * 1000), error, stored_at)
        return None

    def _fallback(self, sku, code):
        return self._cached(sku, code) or Result("unavailable", error=code)

    async def _refresh(self, sku, token):
        self.counts["refreshes"] += 1
        try:
            offer = await self.fetch(sku)
        except asyncio.CancelledError:
            self.counts["cancelled_refreshes"] += 1
            self._finish(token, "cancelled")
            raise
        except SourceFailure as exc:
            self.counts["upstream_failures"] += 1
            self._finish(token, "failure")
            return self._fallback(sku, exc.code)
        self._finish(token, "success")
        if offer is None:
            self.cache.pop(sku, None)
            return Result("not_found")
        stored_at = self.clock()
        self.cache[sku] = (offer, stored_at)
        self.cache.move_to_end(sku)
        while len(self.cache) > self.policy.cache_size:
            self.cache.popitem(last=False)
        return Result("fresh", offer, 0, stored_at=stored_at)

    async def get(self, sku):
        sku_value(sku)
        if self.closed:
            return self._record(Result("unavailable", error="closed"))
        cached = self._cached(sku)
        if cached is not None:
            return self._record(cached)
        flight = self.flights.get(sku)
        if flight is None:
            if len(self.flights) >= self.policy.max_flights:
                self.counts["busy"] += 1
                return self._record(self._fallback(sku, "busy"))
            token = self._admit()
            if token is None:
                self.counts["circuit_open"] += 1
                return self._record(self._fallback(sku, "circuit_open"))
            flight = Flight(asyncio.create_task(self._refresh(sku, token)), token)
            self.flights[sku] = flight
            flight.task.add_done_callback(lambda task: self._retire(sku, flight))
        else:
            if flight.draining or flight.waiters >= self.policy.max_waiters:
                self.counts["busy"] += 1
                return self._record(self._fallback(sku, "busy"))
            self.counts["coalesced"] += 1
        flight.waiters += 1
        try:
            return self._record(await asyncio.shield(flight.task))
        finally:
            flight.waiters -= 1
            if flight.waiters == 0:
                self._drain(flight)
                try:
                    await asyncio.shield(asyncio.gather(flight.task, return_exceptions=True))
                finally:
                    self._retire(sku, flight)

    async def aclose(self):
        self.closed = True
        for flight in self.flights.values():
            self._drain(flight)
        tasks = [flight.task for flight in self.flights.values()]
        await asyncio.gather(*tasks, return_exceptions=True)
        self.flights.clear()
