# SupplyLens

**In progress — milestone 2.** Concurrent validated reads, bounded LRU caching and shared refreshes now work. Circuit breakers, refresh admission limits, metrics and the fault demo are planned. See [design](docs/design.md) and [plan](docs/plan.md).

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

Concurrent refresh callers for the same SKU share one task. Cancelling one caller preserves the others; the last departing caller cancels and awaits unused work. Shutdown closes owned tasks before the HTTP client. This milestone bounds cache size but does not yet limit the number of distinct concurrent refreshes; that admission policy follows in milestone 3.
