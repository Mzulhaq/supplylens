"""Concurrent fan-out with stable order and explicit partial availability."""

import asyncio

from supplylens.contracts import Result, SourceFailure, sku_value


class Service:
    def __init__(self, sources):
        if set(sources) != {"alpha", "beta"}:
            raise ValueError("two_named_sources_required")
        self.sources = {name: sources[name] for name in ("alpha", "beta")}

    async def _one(self, source, sku):
        try:
            offer = await source.fetch(sku)
        except SourceFailure as exc:
            return Result("unavailable", error=exc.code)
        return Result("not_found") if offer is None else Result("fresh", offer, 0)

    async def offers(self, sku):
        sku_value(sku)
        results = await asyncio.gather(
            *(self._one(source, sku) for source in self.sources.values())
        )
        code = 200 if any(r.offer is not None for r in results) else 503
        if all(r.status == "not_found" for r in results):
            code = 404
        return code, {
            "sku": sku,
            "degraded": any(r.status in {"unavailable", "stale"} for r in results),
            "offers": [r.public(name) for name, r in zip(self.sources, results, strict=True)],
        }
