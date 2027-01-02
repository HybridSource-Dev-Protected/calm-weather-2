# Rollback runbook — S0-4: FP cohort pipeline

**Ticket:** [S0-4 Build FP cohort pipeline](https://app.asana.com/1/1202879123772029/project/1214258411590629/task/1214259068020886)
**Sprint:** [Sprint 0 — Diagnostic Foundation & Bug Fixes](https://app.asana.com/1/1202879123772029/project/1214258411590629/task/1214258687920870)
**Risk class:** Low. Additive only — new table, new endpoint, new column. No existing behavior changed.

## What was changed

1. **Schema additions.**
   - New column `predictions.tornet_available INTEGER` (nullable). Populated at prediction-write time via `prediction.get('tornet_available')`; NULL on pre-S0-4 rows.
   - New table `fp_cohort` with 24 tagged columns (see `docs/FP-COHORT-SCHEMA.md`). Created on first `initialize_db()` call after deploy.
2. **New code.**
   - `utils/region_lookup.py` — lat/lon → state (bbox + centroid tiebreak) + NWS-region mapping.
   - `utils/fp_cohort.py` — `refresh_fp_cohort()` (incremental / rebuild modes).
   - Endpoint `POST /api/internal/fp-cohort-refresh` in `app.py`.
3. **Worker wiring.** `utils/prediction_worker.py` polls the new endpoint once every `FP_COHORT_INTERVAL_SECONDS` (default 86400).
4. **Tests.** `tests/test_fp_cohort.py` — 33 tests, passing green in the sandbox against an in-memory DB and against a rebuild run on `db_snapshot.db` producing 1,698 tagged FPs.
5. **Docs.** `docs/FP-COHORT-SCHEMA.md` and `notebooks/fp_cohort_analysis.ipynb`.

## How to verify the rollout is healthy post-deploy

1. `pytest tests/test_fp_cohort.py -q` — must be green.
2. Hit the endpoint manually once: `curl -X POST http://app:5000/api/internal/fp-cohort-refresh`. Response body should include `{"status": "ok", "stats": {...}}` with `total_in_cohort ≈ current FP count`.
3. `sqlite3 tornado_predictions.db "SELECT COUNT(*) FROM fp_cohort"` — should equal the count of `validation_outcome='false_alarm'` rows in `predictions` (±0).
4. Worker logs should show `"FP cohort refresh complete"` once per 24 h.

## When to roll back

Roll back if any of:
- Migration fails on production DB (`fp_cohort` table absent after deploy, or `tornet_available` column missing on `predictions`).
- Refresh endpoint returns 500 on more than one consecutive call.
- Worker starts failing its whole polling loop because of an exception in `_run_fp_cohort_refresh`.
- Storage pressure — unlikely, 1,698 rows × ~250 bytes ≈ 420 KB, but noted for completeness.

Nothing in user-facing read paths depends on `fp_cohort`, so there's no scenario where S0-4 breaks the UX.

## How to roll back

### Fast path — revert the commit (preferred, ~2 min)

```bash
git log --oneline --grep="S0-4" | head -1
git revert <sha> --no-edit
git push origin main
```

The revert touches only:
- `app.py` (removes migration entry, endpoint, fp_cohort init hook).
- `utils/prediction_worker.py` (removes poll).
- `utils/fp_cohort.py`, `utils/region_lookup.py`, `tests/test_fp_cohort.py`, `notebooks/fp_cohort_analysis.ipynb`, `docs/FP-COHORT-SCHEMA.md`, this runbook — all new files, safe to delete.

**The `fp_cohort` table and `predictions.tornet_available` column stay in the DB after revert** — SQLite has no automatic schema rollback. They are harmless (nothing reads them post-revert). Leave them unless disk pressure dictates otherwise; the next S0-4 redeploy will reuse the same rows.

To drop them manually post-revert:

```sql
DROP TABLE IF EXISTS fp_cohort;
-- SQLite pre-3.35 doesn't support ALTER TABLE DROP COLUMN; skip this unless
-- on a very recent SQLite build:
-- ALTER TABLE predictions DROP COLUMN tornet_available;
```

### Slower path — disable without revert

If a revert can't ship, stop the worker from calling the refresh endpoint:

```bash
# In the worker container's env:
export FP_COHORT_INTERVAL_SECONDS=99999999
# restart worker
```

The endpoint still exists but is never called. Freezes cohort staleness; unblocks worker if `_run_fp_cohort_refresh` is the thing blowing up.

## Known safe-to-ignore noise

- `refresh_fp_cohort()` returns `inserted > total_in_cohort` when `INSERT OR REPLACE` counts replaced rows as insertions. Cosmetic — `total_in_cohort` is the source of truth.
- State classification at the NY/NJ metro border puts Manhattan in NJ. Documented in `utils/region_lookup.py`; acceptable for cohort-level aggregation (both land in Northeast).
- `tornet_available` is NULL for every row pre-S0-4 deploy. Sprint 4 will handle the NULLs explicitly when deciding which FPs to retrain on.
