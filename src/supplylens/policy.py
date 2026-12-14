"""Per-source cache and task ownership, confined to one asyncio event loop."""

import asyncio
import math
import time
from collections import OrderedDict
from dataclasses import dataclass

from supplylens.contracts import Result, SourceFailure, sku_value


@dataclass(frozen=True)
class Policy:
    fresh_for: float = 1.0
    stale_for: float = 10.0
    cache_size: int = 64

    def __post_init__(self):
        for value, low, high in ((self.fresh_for, 0.001, 60), (self.stale_for, 0, 3600)):
            if (
                type(value) not in (int, float)
                or not math.isfinite(value)
                or not low <= value <= high
            ):
                raise ValueError("invalid_policy")
        if type(self.cache_size) is not int or not 1 <= self.cache_size <= 256:
            raise ValueError("invalid_policy")


@dataclass
class Flight:
    task: asyncio.Task
    waiters: int = 0


class SourcePolicy:
    def __init__(self, fetch, policy=None, clock=time.monotonic):
        self.fetch = fetch
        self.policy = policy or Policy()
        self.clock = clock
        self.cache = OrderedDict()
        self.flights = {}
        self.closed = False

    def _cached(self, sku, error=None):
        entry = self.cache.get(sku)
        if entry is None:
            return None
        offer, stored_at = entry
        age = max(0, self.clock() - stored_at)
        fresh = age < self.policy.fresh_for
        if fresh or (error is not None and age < self.policy.fresh_for + self.policy.stale_for):
            self.cache.move_to_end(sku)
            return Result("cached" if fresh else "stale", offer, int(age * 1000), error)
        return None

    def _fallback(self, sku, code):
        return self._cached(sku, code) or Result("unavailable", error=code)

    async def _refresh(self, sku):
        try:
            offer = await self.fetch(sku)
        except SourceFailure as exc:
            return self._fallback(sku, exc.code)
        if offer is None:
            self.cache.pop(sku, None)
            return Result("not_found")
        self.cache[sku] = (offer, self.clock())
        self.cache.move_to_end(sku)
        while len(self.cache) > self.policy.cache_size:
            self.cache.popitem(last=False)
        return Result("fresh", offer, 0)

    async def get(self, sku):
        sku_value(sku)
        if self.closed:
            return Result("unavailable", error="closed")
        cached = self._cached(sku)
        if cached is not None:
            return cached
        flight = self.flights.get(sku)
        if flight is None:
            flight = Flight(asyncio.create_task(self._refresh(sku)))
            self.flights[sku] = flight
        flight.waiters += 1
        try:
            return await asyncio.shield(flight.task)
        finally:
            flight.waiters -= 1
            if flight.waiters == 0:
                if self.flights.get(sku) is flight:
                    del self.flights[sku]
                if not flight.task.done():
                    flight.task.cancel()
                await asyncio.gather(flight.task, return_exceptions=True)

    async def aclose(self):
        self.closed = True
        tasks = [flight.task for flight in self.flights.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.flights.clear()
