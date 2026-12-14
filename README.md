# SupplyLens

**Verified December 14, 2026:** 82 tests, Linux/Windows CI and the nonroot Docker demo passed. SupplyLens combines two synthetic supplier offers while making failure and data freshness explicit. It demonstrates async HTTP integration, bounded LRU caching, shared refreshes, circuit recovery and overload handling. See [verification evidence](docs/validation.md), [design](docs/design.md) and [interview guide](docs/interview-guide.md).

Python 3.11 or 3.13. From this repository:

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.lock
python -m pip install --no-deps -e .
python -m pip check
python scripts/demo.py
```

The demo starts three real loopback HTTP servers on temporary ports: two synthetic suppliers and the aggregation API. It sends 12 concurrent requests, verifies one upstream call per supplier, checks the warm cache, induces three supplier failures, verifies the open circuit, waits for cooldown and checks recovery. It also checks a total outage, malformed JSON data, a slowly streamed response and authoritative absence. All waits serve the actual default cache/breaker policy; no clock is mocked. It cleans up servers, clients and tasks, including an injected failure during the burst.

Observed correctness outcomes: 12 callers caused two upstream requests; warm-cache reads and open-circuit reads added zero supplier calls; three failed refreshes opened beta's breaker and a successful probe closed it. Total outage returned 503, both missing offers returned 404, invalid SKU returned 422. These are fixed scenarios, not throughput/latency benchmarks or real supplier outcomes. No external network is needed after dependency installation.

For interactive use, run `supplylens serve`. GET http://127.0.0.1:8000/health checks liveness without contacting suppliers. GET /v1/offers/PEN-1 concurrently reads local supplier origins on ports 9001 and 9002. Without suppliers it returns a sanitized 503. Operator options `--alpha-url` and `--beta-url` belong before `serve`; they can also be set with SUPPLYLENS_ALPHA_URL / SUPPLYLENS_BETA_URL. `.env.example` is not automatically loaded. Each origin must be trusted by the operator. This educational API has no authentication; the CLI binds loopback.

```bash
supplylens --alpha-url http://127.0.0.1:9001 --beta-url http://127.0.0.1:9002 serve --port 8000
# In another terminal (Windows PowerShell: use curl.exe):
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/v1/offers/PEN-1
curl http://127.0.0.1:8000/v1/metrics
```

Suppliers implement `GET /offers/{sku}` and return exactly `{"sku":"PEN-1","currency":"USD","price_cents":125,"stock":8}` or HTTP 404. Inputs are 1–32 uppercase ASCII letters/digits/hyphens, beginning with a letter/digit. Prices and stock are bounded integers, not booleans. URLs cannot be supplied by an API caller. Operator origins allow HTTPS or literal loopback HTTP and forbid credentials, paths, queries and fragments. They are parsed at startup using the same HTTP client's URL rules.

```bash
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
python -m build
```

Substantial AI assistance is used for design, code, tests, documentation and review. No real supplier integration, ML model, production deployment or business impact is claimed. All examples are synthetic and MIT licensed.

With restricted PowerShell activation, use `.\.venv\Scripts\python.exe` and `.\.venv\Scripts\supplylens.exe` directly. Linux/macOS equivalents are `.venv/bin/python` and `.venv/bin/supplylens`.

## Architecture

```mermaid
flowchart LR
    A[Validated SKU] --> F[Concurrent source policies]
    F --> C[Fresh cache or shared refresh]
    C --> B[Admission and circuit state]
    B --> H[Bounded HTTP stream and schema validation]
    H --> S[Fresh, stale, absent or unavailable]
    S --> R[Recheck age and cache identity]
    R --> O[Ordered offers with explicit freshness]
```

Each response preserves alpha/beta order. A usable offer yields HTTP 200; two authoritative absences yield 404; otherwise the API returns 503. A stale or unavailable source sets `degraded`. Every offer includes status, data or null, age in milliseconds or null, and a fixed error classification or null. `Cache-Control: no-store` prevents downstream caching from hiding freshness metadata. This is a read-only aggregation service, not a purchasing system.

## Cache and cancellation

Each source retains at most 64 offers. An offer younger than one second returns as cached. An expired offer triggers a refresh; if that refresh fails, an offer younger than 11 seconds may return as stale with its age and failure classification. Failure never resets its age. Authoritative upstream 404 invalidates old data. At the cutoff stale data is unavailable. All age calculations use monotonic time and all state resets on restart.

The aggregate rechecks ages after both sources finish. An offer that expires while waiting is removed with freshness_expired, before choosing the HTTP status. Reported ages describe response assembly time, not a guarantee about when a client receives the response.

Assembly also confirms the cache still holds the same immutable snapshot. A concurrent 404, newer offer or LRU eviction suppresses the older pending result with offer_invalidated. This conservative choice can reduce availability under heavy cache churn; it avoids retaining unbounded invalidation records or emitting superseded offers.

Concurrent refresh callers for the same SKU share one task. Cancelling one caller preserves the others; the last departing caller cancels and awaits unused work. Shutdown closes owned tasks before the HTTP client. Each source admits at most eight distinct active refreshes and 16 callers per refresh, including its first caller. Excess work gets an immediate busy result, with eligible stale data if available. These application limits do not bound inbound TCP connections or coordinate multiple processes.

## Circuit recovery and observability

Three consecutive dependency failures open a source's circuit for two monotonic seconds. New refreshes fail fast during this cooldown. Then exactly one distinct refresh probes the source; other new refreshes fail fast. A successful response or authoritative 404 closes the circuit; a failed or cancelled probe reopens it. Local overload and cancellation do not count as upstream failures. Fresh cache reads do not probe. There are no automatic retries.

Each opening changes the breaker generation. A response from an earlier generation can still return/cache its own valid offer but cannot close or reset the newer circuit. Counts use completion order, not request-start order. The `GET /v1/metrics` snapshot includes per-source breaker state, consecutive failures, current cache/flight/caller counts and fixed counter names. It contains no origins or SKUs. Counters and cache reset on restart; there is no distributed quota or production monitoring claim.

Cancelled refreshes remain counted until cleanup actually finishes; a draining key rejects new joiners with busy. Status counters describe source decisions, while freshness_expired counts later aggregate exclusions separately. The HTTP deadline is cooperative; event-loop starvation or stalled cancellation cleanup is not a hard real-time guarantee.

The shared HTTP client ignores proxy environment variables and supplier cookies. Redirects and compressed bodies are rejected. Each response is validated from at most 8 KiB of raw bytes under a whole-operation deadline; a slow body cannot evade that deadline by periodically sending bytes. Real loopback HTTP integration tests cover slow bodies, oversized/duplicate-key JSON, redirect rejection, client recovery after failures, cookie rejection and API lifespan cleanup.

## Packaging and tradeoffs

```bash
docker build -t supplylens .
docker run --rm --network none supplylens
```

Docker is optional locally. The image runs the demo as nonroot UID 10001; CI disables external networking while retaining loopback. The wheel contains the library and CLI; the source archive also includes scripts, tests and documentation. [Validation evidence](docs/validation.md) records actual commands and outcomes, including where container checks ran.

- In-memory state makes the demo easy to run. Restart discards caches/counters, and replicas have independent admission and circuit states. There is no SQL persistence, Redis, distributed quota or cross-source consistent snapshot.
- There are no automatic retries. This avoids multiplying traffic during failure; a real integration would choose retry rules based on operation semantics and its own budget.
- Strict response contracts fail closed when suppliers change fields or encodings. A production adapter would need explicit versioning and compatibility decisions.
- The API does not explicitly monitor HTTP client disconnects. Caller-task cancellation is handled safely; disconnected HTTP work may continue until its upstream deadline or normal completion.
- No authentication, TLS server, deployment, cache persistence, inbound connection cap, production tracing or throughput guarantee is provided. HTTPX's own protocol limits handle response headers; this project's 8 KiB cap applies to the body.

The [career-fit notes](docs/career-fit.md) map this project to current employer skill references without promising eligibility or hiring outcomes. The [interview guide](docs/interview-guide.md) includes a walkthrough, answer notes, two resume drafts and a small TTL configuration exercise. Review and understand the AI-assisted work before describing your personal contributions.
