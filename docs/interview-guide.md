# SupplyLens interview guide

## Architecture walkthrough

1. Follow `GET /v1/offers/{sku}` from [`api.py`](../src/supplylens/api.py) to [`service.py`](../src/supplylens/service.py). The service validates the SKU and calls both source policies concurrently with `asyncio.gather`. Results always appear in `alpha`, `beta` order. The API caller supplies a SKU. The operator supplies the two upstream origins.
2. In [`policy.py`](../src/supplylens/policy.py), each source serves a fresh cache hit or attempts a refresh. The per-source LRU holds up to 64 entries. A result is fresh while its age is below 1 second and eligible for stale fallback while its age is below 11 seconds. Both cutoffs are exclusive and measured from the last successful fetch. Requests for the same SKU can share one refresh task.
3. In [`transport.py`](../src/supplylens/transport.py), the upstream call has a cooperative 0.5-second deadline that covers streaming the body. The adapter buffers at most 8 KiB of raw JSON and passes it to [`contracts.py`](../src/supplylens/contracts.py) for strict validation. A supplier `404` removes the cached offer. A dependency failure can fall back to an eligible stale offer.
4. After both calls finish, the service checks the age and cache identity of each result again. It drops any offer that expired or was replaced, removed, or evicted during the wait. The API returns `200` with at least one usable offer, `404` if both suppliers report absence, and `503` otherwise. A stale or unavailable source sets `degraded`.

SupplyLens is a loopback demo with synthetic suppliers. The CLI binds to `127.0.0.1`, and the API has no authentication. Cache entries, in-flight work, and breaker state live within one process and reset on restart. Replicas would maintain independent state, and the aggregate does not guarantee a consistent snapshot across sources. The demo uses no ML models or real supplier data.

## Interview questions and answer notes

1. **How does concurrent fan-out affect the response?** Both sources can make progress at once. The aggregate still waits for both source decisions and preserves stable ordering. The source deadlines bound cooperative upstream work. Total client latency also depends on scheduling and response overhead.
2. **What are the cache states at the exact age boundaries?** At 1 second the offer needs a refresh. On refresh failure or when a refresh cannot be admitted, it is eligible for stale fallback below 11 seconds. At 11 seconds it is unusable. Only a successful fetch of an offer resets its timestamp.
3. **Why recheck age and cache identity after fan-out?** A fast source can return while the other source is still working. During that wait, the first result can expire or a concurrent request can replace, remove, or evict its cache entry. Final assembly checks the same offer object and timestamp, then recomputes age with a monotonic clock. Even a replacement with identical field values invalidates the old snapshot.
4. **What happens when multiple callers request the same SKU and one caller task is cancelled?** Up to 16 callers, including the first, can await a shared task. `asyncio.shield` lets an individual caller cancel without interrupting the others. The last caller leaving cancels unfinished work. The task stays owned and counts toward the 8-refresh limit for that source until cleanup finishes. New callers for that draining SKU receive the `busy` fallback. HTTP disconnects are not explicitly monitored; server-side work may continue until its deadline or normal completion.
5. **How does the breaker recover without a burst of calls?** Three consecutive dependency failures, counted in completion order, open that source's breaker for 2 seconds. One new refresh can then probe it. A valid offer or authoritative `404` closes the breaker. A failed or cancelled probe reopens it, and cancellations do not count as dependency failures. Generation checks prevent older completions from changing newer breaker state.
6. **How is authoritative absence different from failure?** A source `404` means the supplier reported no offer. It invalidates the stored offer and counts as successful contact for the breaker. A timeout, invalid response, or other dependency failure may produce a stale fallback. One absence and one unavailable source produce `503`, because the unavailable source could still have an offer.
7. **What prevents malformed supplier data from entering the cache?** The adapter checks media type, encoding, and the raw byte limit before parsing. Validation requires exactly the four offer fields, a matching SKU, USD, and bounded integer price and stock values. It rejects duplicate keys, booleans as integers, and nonfinite JSON, and exposes fixed error codes instead of supplier bodies.
8. **What do the resource limits cover?** The LRU limits stored offers, admission limits the number of distinct refreshes and attached callers per source, and the metrics use fixed keys. These limits are process-local. Opening more replicas creates separate limits. The app-level limits do not cap all inbound TCP connections.

## Hands-on exercise

Add `--fresh-for` to `supplylens serve` and pass it through app construction to the existing `Policy.fresh_for` field for both sources. Keep the default at 1 second and reuse `Policy` validation so nonfinite or out-of-range values fail at startup. Keep the existing 10-second stale window after the freshness cutoff.

Use the injectable clock in [`tests/test_policy.py`](../tests/test_policy.py) to verify that a configured 2-second TTL serves a cache hit before 2 seconds, attempts a refresh at exactly 2 seconds, and expires at exactly 12 seconds even if the refresh failed and served stale data. Also check that the CLI rejects an invalid TTL before starting the server.

## Draft resume bullets

This project was developed with substantial AI assistance. Use these drafts as a starting point after you can explain the code and tests yourself. Adapt them to reflect the work you personally performed and verified.

- Developed a Python and FastAPI demo that queries two synthetic supplier endpoints concurrently, validates size-limited JSON under per-source deadlines, and reports partial availability.
- Implemented bounded per-source caching, request coalescing, and circuit breakers, with local tests for cancellation, recovery, and invalidation of superseded cache entries.
