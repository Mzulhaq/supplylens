# Verification evidence

Checked December 14, 2026. All supplier inputs and failures are synthetic. Counts below describe correctness scenarios, not throughput, production traffic or business impact.

## Local checks

Windows, Python 3.11.9, using the checked-in dependency locks:

```text
python -m pip install -r requirements.lock
python -m pip install --no-deps -e .
python -m pip check
python -m ruff check .
python -m ruff format --check .
python -m pytest --cov=supplylens --cov-report=term-missing -q
python scripts/demo.py
python -m build
```

- Dependency, Ruff lint and formatting checks passed. 82 tests passed after the demo-review correction.
- Parent-process package statement coverage: 91% (360 statements, 31 missed). CLI subprocess execution is checked separately and is not merged into this number; CLI parent-process coverage is 0%. The demo/tests are outside the package coverage measurement. Statement coverage is not a branch-coverage or reliability guarantee.
- Deterministic async barriers verify fan-out and coalescing. Twelve callers share one refresh per supplier. Default admission rejects a ninth distinct refresh and a seventeenth caller for a key, without counting local overload as a dependency failure.
- Tests exercise exclusive half-open probes, failed/cancelled probes, stale generation completions, exact cache cutoffs, LRU eviction and 404 invalidation.
- Independent review found premature admission release during cancellation cleanup, age expiry during fan-out, late invalid-origin rejection and concurrent invalidation of a pending snapshot. Each was reproduced with a failing regression, fixed and verified. Draining tasks remain counted; aggregate assembly checks age and exact cached snapshot identity.
- Real loopback HTTP tests exercise slow/dripping bodies, oversized and duplicate-key JSON, redirects, ignored proxy environment, rejected supplier cookies, recovery of the client after failure and API lifespan cleanup. The drip case sends chunks below the individual read timeout but exceeds the total operation budget.
- The real three-server demo produced 12 concurrent callers and exactly one burst request to each supplier. Warm-cache and open-circuit reads added zero upstream calls. Three failed refreshes opened beta's circuit; a later probe closed it. Total outage returned 503, two absences 404 and invalid SKU 422. Malformed data produced upstream_invalid; slow streaming produced timeout. No active refreshes remained.
- An injected demo-control failure during the active burst verified that servers, clients and pending tasks were cleaned up. The demo uses actual monotonic waits with the default policy, not a fake clock.
- Final review reproduced a premature demo assertion when supplier requests were still in transit. Counts are now checked after the burst completes; a regression injects 80 ms before each supplier records receipt. This delay is a controlled correctness case, not a performance measurement.
- Wheel and source distribution built successfully. A separate environment installed only the pinned runtime dependencies and wheel. Its package import, dependency check, installed CLI help, CLI HTTP smoke and complete demo passed. CLI smoke checked health 200 and redacted 503 with unavailable local suppliers.

Reproduce the clean runtime installation after building:

```text
python -m venv .verify
# Linux/macOS: source .verify/bin/activate
# Windows PowerShell: .\.verify\Scripts\Activate.ps1
python -m pip install -r requirements-runtime.lock
python -m pip install --no-deps dist/supplylens-0.1.0-py3-none-any.whl
python -m pip check
supplylens --help
python scripts/demo.py
```

## Remote checks

The first three milestone runs passed on Linux Python 3.11/3.13 and Windows Python 3.11. Implementation commit [`e5efdfb`](https://github.com/Mzulhaq/supplylens/commit/e5efdfb677a6282b60e171d25a14c0c4d6c07b7b) passed all four jobs in [CI run 49308487259](https://github.com/Mzulhaq/supplylens/actions/runs/49308487259):

- Linux Python 3.11: dependency check, Ruff, tests, standalone demo and distribution build.
- Linux Python 3.13: the same checks.
- Windows Python 3.11: the same checks.
- Docker: image build and real HTTP fault/recovery demo as nonroot with external networking disabled.

The final documentation commit runs the same complete workflow. Its exact commit/run result is verified in the local portfolio ledger before completion; the [Actions page](https://github.com/Mzulhaq/supplylens/actions/workflows/ci.yml) retains every milestone run.

Docker is unavailable on the local Windows host. These commands passed in the GitHub Actions container job; no local container-success claim is made:

```text
docker build -t supplylens .
docker run --rm --network none supplylens
```

The image uses nonroot UID 10001. The demo uses loopback networking, which remains available with external networking disabled. Repository files are reviewed and scanned for credentials/private paths before each push. Local career documents, ledger and publishing helpers are not included.

Design, implementation, tests, research, documentation and review received substantial AI assistance. Independent review here means a separate AI reviewer, not a human security audit.
