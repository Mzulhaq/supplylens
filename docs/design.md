# SupplyLens design — December 14, 2026

An educational read-only API combines offers from two synthetic suppliers. The portfolio already covers databases, queues, retrieval and inference. This project adds concurrent service integration and explicit behavior during dependency outages. Python 3.11/3.13, FastAPI, asyncio, HTTPX2, pytest, Ruff, GitHub Actions; no paid service, real supplier, ML model, database or production claim.

## Contracts

GET /v1/offers/{sku} accepts 1–32 uppercase ASCII letters/digits/hyphens, beginning with a letter/digit. The caller cannot choose upstream URLs. Two operator-configured origins, alpha and beta, receive GET /offers/{sku}. Defaults are loopback ports 9001 and 9002. Origins contain no credentials, query, fragment or path; HTTP is allowed only for literal loopback addresses, HTTPS is allowed for operator-trusted hosts. Redirects, proxy environment and transparent content decoding are disabled. Source errors never expose URLs, payloads or exception messages.

Each upstream 200 must contain exactly sku, currency=USD, price_cents (integer 0–100,000,000) and stock (integer 0–1,000,000), with the matching SKU. Reject duplicate keys, booleans, invalid UTF-8, nonfinite JSON, unsupported encoding/media type and bodies over 8 KiB. Upstream 404 is authoritative absence: invalidate that cached offer; do not serve stale data. Other statuses, protocol/transport errors and invalid bodies are dependency failures. No automatic retries amplify outages.

Each source operation has a 0.5-second total asyncio deadline, including body streaming, in addition to HTTP timeouts. The aggregate launches both operations concurrently. Cancellation remains cancellation. Deadline values bound cooperative network work, not CPU scheduling or a hard real-time guarantee.

Responses preserve source order and include status (fresh/cached/stale/unavailable/not_found), offer or null, age_ms or null, and a fixed error code or null. Return 200 when at least one offer is usable; 404 when both sources authoritatively say not_found; otherwise 503. Set degraded for stale/unavailable results. GET /health is liveness only; GET /v1/metrics exposes bounded counters and state, no SKUs or origins. Send Cache-Control: no-store so downstream caches cannot hide freshness metadata. No authentication: bind loopback by default.

Recheck each offer's age at aggregate assembly, after both sources finish. Drop a result that crossed its eligibility cutoff while waiting, using freshness_expired. Age describes assembly time, not guaranteed client receipt time. Internal monotonic timestamps never enter HTTP JSON. Supplier cookies are rejected rather than retained in the shared client.

Check the exact cached snapshot identity at assembly too. Concurrent 404, replacement or eviction invalidates the pending snapshot (offer_invalidated). This deliberately prefers missing data over superseded data and keeps invalidation bookkeeping bounded by the cache; it is not a multi-source transactional snapshot.

## Bounded per-source state

Use an LRU cache of at most 64 offers per source. A successful upstream fetch timestamps an immutable validated offer with monotonic time. Age < 1 second is fresh; on a failed refresh only, age < 11 seconds may be served stale. At exactly the cutoff it is ineligible. Successful refresh alone resets age. Failure does not extend it. A 404 removes the entry. Fresh reads touch LRU order; eviction is deterministic. State is process-local and resets on restart.

Coalesce concurrent refreshes of the same SKU into one strong-referenced asyncio task. Each source admits at most 8 distinct active refreshes and 16 callers per refresh (leader included); reject excess immediately with busy or serve eligible stale data. Shield a shared task from an individual caller's cancellation. When its last caller leaves, cancel and await the task, release admission and half-open ownership. Shutdown cancels/awaits every owned task before closing the shared HTTP client. Do not create an unbounded semaphore queue.

A per-source breaker opens after 3 consecutive dependency failures in completion order. Opening increments a generation: completions from calls admitted in an older generation may return/cache their own valid data but cannot change breaker state. Open lasts 2 monotonic seconds. After cooldown exactly one new distinct refresh is the half-open probe; other refreshes fail fast. Probe success or authoritative 404 closes and resets failures; probe failure reopens. Cancelling a probe reopens without counting it as a dependency failure, preventing a stuck half-open state. Ordinary cancellation and local overload never increment upstream failure counts. Fresh cache hits do not probe. There is no distributed coordination or global traffic guarantee.

The service explicitly exposes stale information for learning; it does not promise current price/availability or perform purchases. Production would need authentication, admission at the server/proxy boundary, distributed policies if replicated, secure operator configuration, retention/metrics planning, and service-specific retry decisions. Application flight limits do not bound all inbound TCP connections.

Cancelled tasks remain owned and counted while their cleanup drains. New callers for a draining key receive busy. Fixed status counters describe source decisions; freshness_expired separately counts offers removed during aggregate assembly. No SKU labels grow the metric key set.

## Milestone plan

1. Runnable CLI/API, strict upstream adapter, concurrent fan-out and typed failure results; minimal CI and tests. Publish only after local verification and privacy review.
2. Bounded LRU freshness/staleness policy and coalesced refreshes; boundary, concurrency and cancellation tests. Validate and push.
3. Circuit breaker generations, half-open recovery, bounded admission/metrics and failure integration. Validate and push.
4. Real local HTTP demo with synthetic fault scenarios, packaging/container CI, walkthrough, interview guide, exercise and honest resume drafts. Review, run setup/demo/tests/build, push.
5. Record successful remote evidence, push final documentation, verify its exact commit/CI, complete ledger.

Actual scope/commit/push time/evidence remain in the local portfolio ledger. History is produced by real development, not backdating or retrospective splitting. Substantial AI assistance is disclosed.
