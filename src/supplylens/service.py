"""Concurrent fan-out with stable order and explicit partial availability."""

import asyncio

from supplylens.contracts import sku_value
from supplylens.policy import SourcePolicy


class Service:
    def __init__(self, sources):
        if set(sources) != {"alpha", "beta"}:
            raise ValueError("two_named_sources_required")
        self.sources = {
            name: sources[name]
            if isinstance(sources[name], SourcePolicy)
            else SourcePolicy(sources[name].fetch)
            for name in ("alpha", "beta")
        }

    async def offers(self, sku):
        sku_value(sku)
        results = await asyncio.gather(*(source.get(sku) for source in self.sources.values()))
        results = [
            source.finalize(result)
            for source, result in zip(self.sources.values(), results, strict=True)
        ]
        code = 200 if any(r.offer is not None for r in results) else 503
        if all(r.status == "not_found" for r in results):
            code = 404
        return code, {
            "sku": sku,
            "degraded": any(r.status in {"unavailable", "stale"} for r in results),
            "offers": [r.public(name) for name, r in zip(self.sources, results, strict=True)],
        }

    async def aclose(self):
        await asyncio.gather(*(source.aclose() for source in self.sources.values()))

    def metrics(self):
        return {name: source.metrics() for name, source in self.sources.items()}
