# Rollback runbook — S0-2: TorNet NumPy/TensorFlow fix

**Ticket:** [S0-2 Fix TorNet NumPy/TensorFlow version mismatch](https://app.asana.com/1/1202879123772029/project/1214258411590629/task/1214259015698276)
**Sprint:** [Sprint 0 — Diagnostic Foundation & Bug Fixes](https://app.asana.com/1/1202879123772029/project/1214258411590629/task/1214258687920870)
**Risk class:** Low. Changes are localized to `models/tornado_ai.py::predict_tornet` and add one test file. No schema, no config, no model-weights churn.

## What was changed

1. New module-level helper `_to_np(x)` in `models/tornado_ai.py` — coerces either an `EagerTensor` or an `np.ndarray` to `np.ndarray`, removing the crash path where `.numpy()` was called on an already-numpy value.
2. Five call sites inside `predict_tornet` rewritten to route through `_to_np(...)` instead of `.numpy()`.
3. The head-layer loop's `except Exception: pass` narrowed to `except (TypeError, ValueError) as _layer_err:` with a `logger.warning` that includes the layer name. Real bugs now surface; the documented Input-layer shape-mismatch skips still work.
4. `tests/test_tornet_inference.py` added — three `_to_np` unit tests plus three `predict_tornet` integration tests that use tiny in-memory stand-in Keras models (no production weights needed).

Nothing else in the file changed. The public API of `predict_tornet` is unchanged — it still returns `Optional[float]` and still returns `None` when the branch is not loaded.

## How to verify the rollout is healthy post-deploy

1. `pytest tests/test_tornet_inference.py -q` — must be green.
2. Tail the app log for 60 minutes. There should be **zero** lines matching `predict_tornet failed` and **zero** lines matching `predict_tornet: skipped head layer`. Either indicates the new defensive path tripped a case we haven't seen before.
3. Check the daily FP mitigation report (scheduled task `s0-2-tornet-health`) — it only posts when something is off, so silence is good.
4. Confirm the Sprint 0 exit criterion: 7 consecutive days with zero TorNet inference errors.

## When to roll back

Roll back **immediately** if any of:

- Production CSI or POD drops by more than 2 points vs the S0 baseline over any 24-hour window.
- The health report flags more than 3 `predict_tornet failed` warnings in any hour.
- `pytest tests/test_tornet_inference.py` fails on main.
- A new, unrelated TF error surfaces (`InvalidArgumentError`, `ResourceExhaustedError`) that was not seen pre-deploy.

## How to roll back

### Fast path — revert the commit (preferred, ~2 min)

```bash
git log --oneline --grep="S0-2" | head -1           # find the SHA
git revert <sha> --no-edit
git push origin main
# Redeploy via whatever pipeline ships main → prod
```

`git revert` is safe because the change is isolated to `models/tornado_ai.py` and `tests/test_tornet_inference.py`. There is no migration to unwind and no new config key to clean up.

### Slower path — hot-patch without revert (~5 min)

If CI is down and a revert can't ship, you can neuter the new defensive path without reverting by flipping `predict_tornet` to the "no TorNet" branch:

```bash
# In the running container, edit models/tornado_ai.py and at the top of
# predict_tornet insert:
#     return None
# This forces every caller to fall back to predict() (HRRR-only).
# Restart the app worker.
```

This trades precision for stability until the real rollback can ship. The FP rate will look like Apr 22–23 again until you revert.

### Nuclear path — pin to pre-S0-2 image

```bash
docker pull calm/tornado:<pre-s0-2-tag>
docker stop calm-tornado-api && docker rm calm-tornado-api
docker run -d --name calm-tornado-api --env-file .env calm/tornado:<pre-s0-2-tag>
```

Use this only if the revert also breaks something — unlikely given the scope.

## Post-rollback steps

1. Reopen [S0-2 in Asana](https://app.asana.com/1/1202879123772029/project/1214258411590629/task/1214259015698276), move back to **In Progress**, paste the log excerpt that triggered the rollback.
2. Update the scheduled `s0-2-tornet-health` task to alert on the rollback SHA so the next deploy doesn't regress silently.
3. Schedule a post-mortem before attempting the fix again — the failure mode almost certainly means there is a second code path (outside `predict_tornet`) that also calls `.numpy()` unconditionally, or a Keras save-format quirk I missed.

## Known safe-to-ignore noise

- If `tf.keras.Model(self.weather_model.input, _embed_layer.output)` raises a `ValueError` about Functional vs Sequential models, the outer `except Exception` on line 519 still catches it and zero-fills `w_embed`. That pre-existing behavior is unchanged.
- `logger.warning("predict_tornet: skipped head layer ...")` at deploy-time with the `dropout` layer name is expected once during model warmup — it's the InputLayer's one-time quirk and does not affect output.
