# SupplyLens implementation plan

**Goal:** Demonstrate bounded async integration and truthful degraded results for two synthetic suppliers.
**Architecture:** A strict HTTP adapter validates offers. Per-source policy objects own cache, tasks and breaker state on one event loop. The API aggregates results; lifespan owns the shared client and closes tasks first.
**Tech stack:** Python 3.11/3.13, FastAPI, HTTPX2, pytest, Ruff, Docker, GitHub Actions.
**Spec:** [design.md](design.md). User authorized continuous implementation and milestone publication.

## Global constraints and review focus

Copy limits from the design into validated Policy defaults; all state stays per process. Never let failure renew stale age, one cancelled waiter cancel others, older completions close a newer open circuit, 404 preserve stale stock, or streamed bodies bypass the byte/deadline cap. Tests below own these cases. Keep each public milestone runnable and label planned features until implemented.

## 1. Validated concurrent foundation

Files: src/supplylens/contracts.py (Offer, Result, validation), transport.py (HTTP fetch), service.py (aggregate), api.py, cli.py, tests/test_foundation.py, pyproject/locks/CI/README.
Interfaces: async HTTPSource.fetch(sku)->Offer|None, raising SourceFailure(code); Service.offers(sku)->(status, dict). create_app(service) registers health/offers; origins validated at startup.
- [x] Write tests for strict payload/origin/SKU validation, 200/404/503 and fan-out using controlled independent async barriers. Run them before implementing; expect missing behavior.
- [x] Implement adapter with raw streamed 8 KiB cap and 0.5 s timeout, no redirects/proxies/encoding, redacted errors. Test oversized, wrong SKU, duplicate/nonfinite JSON, timeout and cancellation.
- [x] Run pytest, Ruff, CLI HTTP smoke; inspect staged files, verify identity, create and push foundation, record exact CI.

## 2. Cache and coalescing

Files: policy.py, service.py, tests/test_policy.py. Interface: async SourcePolicy.get(sku)->Result; async aclose(); clock injection only for deterministic policy tests.
- [x] Write failing tests: same-key 12 callers yield one fetch, fresh read avoids fetch, stale fallback expires at 11 s, failure preserves age, 404 invalidates, LRU capacity, one cancelled waiter preserves other callers, last waiter cancels/cleans its flight.
- [x] Implement per-source LRU/cache task ownership; retain task until finished; return immutable offer values. Inject cooperative async fetch and monotonic clock at construction.
- [x] Run suite/Ruff; update implemented scope, scan, push and record CI.

## 3. Breakers, bounds and observability

Files: policy.py, api.py, tests/test_breaker.py and integration tests.
- [x] Write failing tests: exactly 3 failures open, cooldown permits one probe, success/404 closes, failed/cancelled probe reopens, old generations cannot reset new state, 8 flights/16 callers hard admission, rejected load does not count failures, bounded counters contain no keys.
- [x] Implement state machine without awaits in state transitions; integrate metrics/close. Exercise deadlines and error paths over real loopback HTTP as well as deterministic barriers.
- [x] Run suite/Ruff; review newly changed files, push and record CI.

## 4. Executable demo, documentation and packaging

Files: scripts/demo.py, tests/test_demo.py, Dockerfile, MANIFEST.in, docs/interview-guide.md, docs/validation.md and README.
- [x] Real synthetic servers expose healthy, slow, malformed and failing responses; demo calls public HTTP API and checks warm-cache, stale fallback, opening, half-open recovery and total outage. Record actual request counts; no latency benchmark promises.
- [x] Test cleanup/failure paths. Build/install wheel in clean environment; run documented CLI and demo. Configure nonroot Docker build/demo in CI; remote execution is required before completion.
- [x] Independent final review, fix material findings with regression checks, full local verification, scan and push. Implementation CI run 49308487259 passed all four jobs.

## 5. Final evidence

Document actual implementation results and limitations; scan and push evidence. The final post-push gate verifies public remote/local commit match, clean worktree and exact final CI before marking the local portfolio ledger complete. That ledger records the final commit and post-push result, which cannot be embedded into the same commit itself. The public Actions page retains the corresponding run.
