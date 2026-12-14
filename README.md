# SupplyLens

**In progress — milestone 3.** Concurrent validated reads, bounded LRU caching, shared refreshes, circuit breakers, admission limits and metrics now work. The standalone fault demo and final packaging verification are next. See [design](docs/design.md) and [plan](docs/plan.md).

Python 3.11 or 3.13. From this repository:

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.lock
python -m pip install --no-deps -e .
python -m pip check
supplylens serve
```

GET http://127.0.0.1:8000/health works without upstreams. GET /v1/offers/PEN-1 concurrently reads the two local synthetic supplier origins (ports 9001 and 9002). Without running suppliers it returns a sanitized 503. Operator options `--alpha-url` and `--beta-url` belong before `serve`; they can also be set with SUPPLYLENS_ALPHA_URL / SUPPLYLENS_BETA_URL. Each origin must be trusted by the operator. This local educational API has no authentication; keep its default loopback binding.

```bash
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
```

Substantial AI assistance is used for design, code, tests, documentation and review. No real supplier integration, ML model, production deployment or business impact is claimed. All examples are synthetic and MIT licensed.

## Cache and cancellation

Each source retains at most 64 offers. An offer younger than one second returns as cached. An expired offer triggers a refresh; if that refresh fails, an offer younger than 11 seconds may return as stale with its age and failure classification. Failure never resets its age. Authoritative upstream 404 invalidates old data. At the cutoff stale data is unavailable. All age calculations use monotonic time and all state resets on restart.

The aggregate rechecks ages after both sources finish. An offer that expires while waiting is removed with freshness_expired, before choosing the HTTP status. Reported ages describe response assembly time, not a guarantee about when a client receives the response.

Assembly also confirms the cache still holds the same immutable snapshot. A concurrent 404, newer offer or LRU eviction suppresses the older pending result with offer_invalidated. This conservative choice can reduce availability under heavy cache churn; it avoids retaining unbounded invalidation records or emitting superseded offers.

Concurrent refresh callers for the same SKU share one task. Cancelling one caller preserves the others; the last departing caller cancels and awaits unused work. Shutdown closes owned tasks before the HTTP client. Each source admits at most eight distinct active refreshes and 16 callers per refresh, including its first caller. Excess work gets an immediate busy result, with eligible stale data if available. These application limits do not bound inbound TCP connections or coordinate multiple processes.

## Circuit recovery and observability

Three consecutive dependency failures open a source's circuit for two monotonic seconds. New refreshes fail fast during this cooldown. Then exactly one distinct refresh probes the source; other new refreshes fail fast. A successful response or authoritative 404 closes the circuit; a failed or cancelled probe reopens it. Local overload and cancellation do not count as upstream failures. Fresh cache reads do not probe. There are no automatic retries.

Each opening changes the breaker generation. A response from an earlier generation can still return/cache its own valid offer but cannot close or reset the newer circuit. Counts use completion order, not request-start order. The `GET /v1/metrics` snapshot includes per-source breaker state, consecutive failures, current cache/flight/caller counts and fixed counter names. It contains no origins or SKUs. Counters and cache reset on restart; there is no distributed quota or production monitoring claim.

Cancelled refreshes remain counted until cleanup actually finishes; a draining key rejects new joiners with busy. Status counters describe source decisions, while freshness_expired counts later aggregate exclusions separately. The HTTP deadline is cooperative; event-loop starvation or stalled cancellation cleanup is not a hard real-time guarantee.

The shared HTTP client ignores proxy environment variables and supplier cookies. Redirects and compressed bodies are rejected. Each response is validated from at most 8 KiB of raw bytes under a whole-operation deadline; a slow body cannot evade that deadline by periodically sending bytes. Real loopback HTTP integration tests cover slow bodies, oversized/duplicate-key JSON, redirect rejection, connection reuse after failures, cookie rejection and API lifespan cleanup.
