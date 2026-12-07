# Phase 5, Task 5.2 — compute caps audit (free-tier safety)

Audit date: 2026-12-07. Machine: Windows 11 dev box, 12 logical CPUs,
Eclipse SUMO 1.26.0. Commit audited: `eb45a6f` (Task 5.1 done, no code changed
for this audit — verification only).

AGENTS.md §11 requires the deployment to be free and safe on small machines:
"Cap compute: limit simulation length (e.g. 15-30 simulated minutes plus
warm-up), optimizer iterations, and parallel workers, all set in config. Detect
CPU count and never exceed it." and "Cache simulation results by hash of
(network, demand, signal plan, seed) to avoid repeating runs."

Every cap below exists, is defined in `backend/app/config.py` (the one module
allowed to own numeric constants), and is enforced by the code quoted next to
it.

## Caps at a glance

| Cap | Value | Config line | Enforced in |
|---|---|---|---|
| Evaluated slice | `EVAL_S = 1800` s (30 simulated min) | `config.py:26` | `demand/flows.py:268` (flow end = warm-up + eval), `optimize/optimizer.py:364-376`, `api/jobs.py:455`, `sim/metrics.py:247-250` |
| Warm-up | `WARMUP_S = 300` s (5 min) | `config.py:24` | same calls as above (excluded from every metric, `sim/metrics.py:84-93`) |
| Candidates per period | `MAX_CANDIDATES = 40` | `config.py:42` | `optimize/optimizer.py:212` → `optimize/candidates.py:197` |
| Seeds (default) | `SEEDS = [3, 7, 11]` | `config.py:22` | `optimize/optimizer.py:163`, `api/jobs.py:458` |
| Seeds (request cap) | `SEEDS_MAX = 5`; this deployment serves 3 fixed seeds | `api/jobs.py:85` | `api/jobs.py:297-313`, refused at `api/jobs.py:706-708` |
| Parallel workers | `MAX_WORKERS = 4`, effective `max(1, min(cpu-1, MAX_WORKERS))` | `config.py:47` | `main.py:144-147`, `jobs/runner.py:135-141` (executor sizing `jobs/runner.py:149-151`) |
| Run cache | on | — (path: `config.DATA_DIR / "cache.db"`) | `optimize/cache.py:118`, used in `optimize/optimizer.py:186-188` + `:235-243`, `api/jobs.py:457` (simulate) and `:563` (optimize), `scripts/optimize_headless.py:228` |

## 1. Simulation length: `EVAL_S = 1800` + `WARMUP_S = 300`

```python
# backend/app/config.py:21-26
# Fixed seeds for reproducible runs; every candidate is evaluated on all of them (AGENTS §7).
SEEDS = [3, 7, 11]
# Warm-up time excluded from metrics, in simulated seconds (AGENTS §11).
WARMUP_S = 300
# Capped evaluation slice after warm-up, in simulated seconds (AGENTS §11).
EVAL_S = 1800
```

Where it is enforced:

- `backend/app/demand/flows.py:268` writes every flow with
  `end_s=warmup_s + eval_s`, so no vehicle is generated beyond second 2100
  (35 simulated minutes: 5 min warm-up + 30 min measured).
- `backend/app/optimize/optimizer.py:364-376` (`_evaluate`) passes
  `warmup_s=cfg.WARMUP_S, eval_s=cfg.EVAL_S, end_s=cfg.WARMUP_S + cfg.EVAL_S`
  to every before/candidate evaluation; there is no other run length.
- `backend/app/api/jobs.py:455` uses the same `end_s = cfg.WARMUP_S +
  cfg.EVAL_S` for `simulate`.
- `backend/app/sim/metrics.py:245-250` refuses (`ValueError`) to summarize a
  window that extends past `end_s`, so a shortened run cannot silently report
  metrics from a different window.

## 2. Optimizer iterations: `MAX_CANDIDATES = 40`

```python
# backend/app/config.py:40-42
# Hard cap on optimizer candidates per period, so one period never exceeds the
# compute budget (AGENTS §11: cap optimizer iterations; Task 2.7).
MAX_CANDIDATES = 40
```

Enforced in `backend/app/optimize/optimizer.py:212`:

```python
candidates = generate_candidates(plan, cfg, cfg.MAX_CANDIDATES)
```

and in `backend/app/optimize/candidates.py:189-199`, which stops collecting
once `len(candidates) >= max_n` (and raises for `max_n < 1`); the base plan is
always included. `backend/tests/test_candidates.py:41-47` asserts
`1 <= len(candidates) <= config.MAX_CANDIDATES` for both a base and a full
grid. The result reports the count it actually evaluated
(`candidates_evaluated`), and this audit's cold run printed
`15 candidates` per period (the grid was smaller than 40 for the fixture's
cycle range — the cap is an upper bound, not a target).

## 3. Seeds: `SEEDS = [3, 7, 11]`, request capped at 5 (3 available here)

```python
# backend/app/config.py:21-22
# Fixed seeds for reproducible runs; every candidate is evaluated on all of them (AGENTS §7).
SEEDS = [3, 7, 11]
```

```python
# backend/app/api/jobs.py:83-85 (SEEDS_MAX, next to the contract helpers)
# docs/api.md: `seeds` defaults to the config list and is capped at 5. This is a
# contract limit, not a model parameter, so it stays next to the endpoint.
SEEDS_MAX = 5
```

```python
# backend/app/api/jobs.py:297-313
def _seed_checks(seeds: int | None) -> tuple[list[int], str | None]:
    """The seed list to simulate, or an error message; never silently clamped.

    The configured ``config.SEEDS`` are the reproducible seed set. A request may
    ask for fewer of them (1..min(5, len(SEEDS))); asking for more cannot be
    honoured without inventing seeds, so it is refused instead.
    """
    if seeds is None:
        return list(cfg.SEEDS), None
    available = min(SEEDS_MAX, len(cfg.SEEDS))
    if not 1 <= seeds <= available:
        return [], (
            f"seeds = {seeds} is not usable: this deployment has "
            f"{len(cfg.SEEDS)} fixed seed(s) and the contract caps the request at "
            f"{SEEDS_MAX}; choose 1..{available}"
        )
    return list(cfg.SEEDS[:seeds]), None
```

`POST /projects/{id}/optimize` calls it and refuses over-cap requests with
`400 VALIDATION` (`api/jobs.py:706-708`). `POST /simulate` has no `seeds` field
at all (`SimulateBody`, `api/jobs.py:110-115`) and always runs the configured
`cfg.SEEDS` (`api/jobs.py:458`). Direct check against the running code:

```
$ ..\.venv\Scripts\python.exe -c "... _seed_checks(n) ..."
EVAL_S 1800 WARMUP_S 300 MAX_CANDIDATES 40 SEEDS [3, 7, 11] MAX_WORKERS 4
seeds None -> ([3, 7, 11], None)
seeds 1 -> ([3], None)
seeds 3 -> ([3, 7, 11], None)
seeds 4 -> ([], 'seeds = 4 is not usable: this deployment has 3 fixed seed(s) and the contract caps the request at 5; choose 1..3')
seeds 5 -> ([], 'seeds = 5 is not usable: this deployment has 3 fixed seed(s) and the contract caps the request at 5; choose 1..3')
seeds 6 -> ([], 'seeds = 6 is not usable: this deployment has 3 fixed seed(s) and the contract caps the request at 5; choose 1..3')
```

So the default is 3 seeds, the contract ceiling is 5, and on this deployment
(3 configured seeds) anything above 3 is refused rather than fabricated.

## 4. Workers: `max(1, min(cpu_count - 1, MAX_WORKERS))`

```python
# backend/app/config.py:44-47
# Hard cap on parallel SUMO workers (AGENTS §11: cap parallel workers, detect
# CPU count and never exceed it; Task 3.1). The API reports the effective
# value as max(1, min(os.cpu_count() - 1, MAX_WORKERS)).
MAX_WORKERS = 4
```

```python
# backend/app/main.py:144-147 (reported by GET /health)
def cpu_workers() -> int:
    """Effective SUMO worker count (AGENTS §11: detect CPUs, never exceed them)."""
    cpus = os.cpu_count() or 1
    return max(1, min(cpus - 1, cfg.MAX_WORKERS))
```

```python
# backend/app/jobs/runner.py:135-141 (the actual pool size)
def cpu_workers() -> int:
    """Effective worker count: detect CPUs, never exceed them (AGENTS.md §11).

    Same rule and config cap as the ``cpu_workers`` field of ``/health``.
    """
    cpus = os.cpu_count() or 1
    return max(1, min(cpus - 1, cfg.MAX_WORKERS))
```

The job executor is sized with that function (`jobs/runner.py:149-151`), so a
1-CPU machine gets 1 worker, a 4-CPU machine gets 3, and no machine gets more
than `MAX_WORKERS = 4` or more than CPU−1. On this 12-CPU box:

```
os.cpu_count 12, runner.cpu_workers 4, main.cpu_workers 4, SEEDS_MAX 5
```

`backend/tests/test_api_health.py:40` asserts `/health` reports exactly
`max(1, min((os.cpu_count() or 1) - 1, cfg.MAX_WORKERS))`.

In addition to the pool cap, `api/jobs.py:33-35` holds one process-wide
`_sim_lock` around the SUMO workload of both job kinds, so even with several
queued projects at most one SUMO optimization/simulation runs at a time
(concurrent SUMO processes inside the process: 1, ≤ CPU−1 by construction).

## 5. Run cache active in `optimize_period` and `simulate`

```python
# backend/app/optimize/optimizer.py:183-188 — the "before" scenario goes through the cache
before = before_scenario(net_path, junction_id)
_add_vtypes(before, vtypes_path)
before_result = _evaluate(
    runner, before, routes_path, seeds, cfg, junction_id, weights, cache
)
```

```python
# backend/app/optimize/optimizer.py:364-376 — every evaluation uses the same window/key
return evaluate_across_seeds(
    runner,
    scenario,
    routes_path,
    seeds,
    warmup_s=cfg.WARMUP_S,
    eval_s=cfg.EVAL_S,
    end_s=cfg.WARMUP_S + cfg.EVAL_S,
    net_path=scenario.net_path,
    junction_id=junction_id,
    weights=weights,
    cache=cache,
)
```

`evaluate_plan` (`optimize/evaluate.py:221-250`) builds the key from the net
bytes, routes bytes, additional-file bytes, seed and end time, returns on a hit,
and stores the metrics on a miss (scores are always recomputed from the current
weights). The cache is created once per job and shared by all periods:

```python
# backend/app/api/jobs.py:561-563 (optimize job)
raw_results: list[dict] = []
skipped: list[dict] = []
with RunCache(_cache_path()) as cache:
```

```python
# backend/app/api/jobs.py:456-457 (simulate job, Task 3.7 wiring)
runs: list[dict] = []
with RunCache(_cache_path()) as cache:
```

`scripts/optimize_headless.py:228` opens the same `RunCache()` (default
`data/cache.db`), and `normalise_net_for_cache` strips netconvert's timestamp
banner (`optimizer.py:321-341`) so a rebuilt net still matches its cached runs.

## 6. Cache speedup evidence

Commands (identical except `--out`):

```
.venv\Scripts\python.exe scripts\optimize_headless.py --osm backend/tests/fixtures/crossing.osm.xml --csv backend/tests/fixtures/demand_simple_approach.csv --out data\tmp\caps-cold
.venv\Scripts\python.exe scripts\optimize_headless.py --osm backend/tests/fixtures/crossing.osm.xml --csv backend/tests/fixtures/demand_simple_approach.csv --out data\tmp\caps-warm
```

`demand_simple_approach.csv` covers AM and PM only; midday and night print the
AGENTS §7 `no_data` refusal in both runs (not simulated).

### 6a. The two instructed runs (shared cache already warm)

`data/cache.db` already held 684 runs from earlier work, so both runs were warm:

| Run | Wall (whole command) | AM: wall / cache hits | PM: wall / cache hits |
|---|---|---|---|
| `--out data\tmp\caps-cold` | 2.00 s | 0.8 s / 48 | 0.4 s / 48 |
| `--out data\tmp\caps-warm` | 1.76 s | 0.5 s / 48 | 0.4 s / 48 |

`Work :` lines, cold-run log:

```
Work   : 15 candidates on 3 seed(s), 0.8 s, 48 cache hit(s)
Work   : 15 candidates on 3 seed(s), 0.4 s, 48 cache hit(s)
```

`Work :` lines, warm-run log:

```
Work   : 15 candidates on 3 seed(s), 0.5 s, 48 cache hit(s)
Work   : 15 candidates on 3 seed(s), 0.4 s, 48 cache hit(s)
```

48 hits = (1 before + 15 candidates) × 3 seeds, i.e. **every** run of both
periods came from the cache; the remaining time is netconvert, CSV parsing,
Webster and writing `results.json`.

### 6b. A genuine cold/warm pair (same commands, cache set aside)

To show the speedup itself rather than a cache that was already full, the
shared `data/cache.db` was copied to `data/tmp/cache-backup/` and moved aside
for one cold run and the warm re-run that followed, then restored (verified
afterwards: all 96 keys the cold run wrote already existed in the original
684-row cache — `new_not_in_original 0` — so restoring lost nothing and
`data/cache.db` is back at 684 rows).

| Run | Cache state | Wall (whole command) | AM: wall / cache hits | PM: wall / cache hits |
|---|---|---|---|---|
| `--out data\tmp\caps-cold-true` | empty | **47.77 s** | 22.3 s / 0 | 24.8 s / 0 |
| `--out data\tmp\caps-warm-true` | filled by the cold run | **1.91 s** | 0.7 s / 48 | 0.4 s / 48 |

`Work :` lines, true-cold log:

```
Work   : 15 candidates on 3 seed(s), 22.3 s, 0 cache hit(s)
Work   : 15 candidates on 3 seed(s), 24.8 s, 0 cache hit(s)
```

`Work :` lines, true-warm log:

```
Work   : 15 candidates on 3 seed(s), 0.7 s, 48 cache hit(s)
Work   : 15 candidates on 3 seed(s), 0.4 s, 48 cache hit(s)
```

Total command wall time drops 47.77 s → 1.91 s (≈25×), and the per-period
optimizer time drops 22.3 s → 0.7 s and 24.8 s → 0.4 s.

This matches the numbers recorded when the CLI landed (commit `bd4a5e6`,
same fixture and CSV): "45.6 s, 0 cache hits" cold, and "48 cache hits per
period, 2.7 s total" on a warm re-run. Same order of magnitude, same hit
pattern.

### 6c. The cached numbers are the same numbers

Comparing all four `results.json` files field by field (ignoring `generated`,
`wall_time_s`, `cache_hits` and each run's `cached` flag) the payloads are
identical. The only differences are exactly the cache bookkeeping:

```
DIFF /periods[0]/after/runs[*]/cached     True  vs False
DIFF /periods[0]/after/cache_hits          3     vs 0
DIFF /periods[0]/cache_hits               48     vs 0
DIFF /periods[0]/wall_time_s             0.8     vs 22.3
DIFF /periods[2]/... (same four fields)  ...
DIFF /generated        '2026-12-07T14:11:32' vs '2026-12-07T14:12:38'
```

So AM before/after (15.67 → 18.35 s delay) and PM before/after (56.05 →
20.42 s delay, plan NS 25 s / EW 12 s, GEH matches at approach level) are
bit-identical between the cold and warm runs: the cache reuses metrics, it does
not change a result.

## 7. Worst case for one optimize job is bounded

- Per period: 1 "before" plan + at most `MAX_CANDIDATES = 40` candidates = **41
  plans**, each evaluated on at most `len(SEEDS) = 3` seeds → **≤ 123 SUMO runs
  per period**.
- Per job: at most the 4 configured `PERIODS` → **≤ 492 SUMO runs** (periods
  with no counts, or saturated beyond a two-phase plan, are refused before any
  candidate is generated).
- Every run is capped at `WARMUP_S + EVAL_S = 2100` simulated seconds, so the
  length of one run can never grow with the project.
- Measured cold cost on the fixture and this 12-CPU box: 22.3 s / 48 runs =
  **≈0.46 s** per run (AM) and 24.8 s / 48 = **≈0.52 s** per run (PM). Even at a
  conservative 1–2 s per run, the worst-case job is 492 × (1–2 s) ≈ **8–16
  minutes**, i.e. 41 × 3 ≈ 64 s per period at the measured ≈0.52 s; with a warm
  cache it is seconds (the whole two-period fixture job above: 1.91 s).
- Workers: the job pool is `max(1, min(cpu_count − 1, MAX_WORKERS))` — 4 on
  this 12-CPU machine, 3 on a 4-CPU Oracle VM, 1 on a 1-CPU box — and the
  process-wide `_sim_lock` means at most one SUMO workload is active at a time,
  so the number of parallel SUMO processes never exceeds CPU−1 (AGENTS §11).

**Conclusion:** each of the AGENTS §11 compute caps is present in
`backend/app/config.py`, enforced by the code path quoted above (not just
documented), and the run cache demonstrably removes almost all of the repeated
SUMO work (47.77 s → 1.91 s on the fixture with identical metrics). A single
optimize job's cost is bounded by 41 plans × 3 seeds × 4 periods at ≤ 2100
simulated seconds each, and workers never exceed CPU−1.

## Findings

Nothing missing or wrong: every cap in Task 5.2 exists with the agreed value
(`EVAL_S = 1800 ≤ 1800`, `WARMUP_S = 300`, `MAX_CANDIDATES = 40`, `SEEDS =
[3, 7, 11]`, request ceiling 5, `MAX_WORKERS = 4` with the CPU−1 rule) and is
enforced where the table says. Two observations, neither a defect and neither
changed by this audit:

1. `SEEDS_MAX = 5` is the contract ceiling, but this deployment only defines 3
   fixed seeds, so requests for 4 or 5 are refused with a plain message rather
   than inventing seeds. That is the intended, honest behaviour; the 5 ceiling
   can only bind on a deployment with 5+ configured seeds.
2. `cpu_workers()` exists twice (`app/main.py` and `app/jobs/runner.py`) with
   identical bodies, because `/health` and the executor both need it without a
   circular import. Only the `/health` copy has an explicit assertion
   (`backend/tests/test_api_health.py:40`); the two values were compared during
   this audit and agree (4 and 4 on this machine). The over-cap seed refusal is
   likewise exercised by inspection/manual call here, not by a dedicated unit
   test.

Verification after the audit (no code touched):

```
.venv\Scripts\python.exe -m pytest backend\tests -q
202 passed, 1 warning in 27.63s
```
