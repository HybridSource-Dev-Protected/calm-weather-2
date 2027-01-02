# CALM Design Documentation — Change Log

Running record of design-plan updates and sprint work completions. Each entry dated. Newest first.

## 2026-04-24 (evening) — model restored from backup + silent-fallback guards shipped

**Restored `tornado_ai_combined.h5` from the Apr 15 pre-TorNet backup.** Quarantined the corrupt file as `tornado_ai_combined.h5.corrupt-20260424`, copied backup into place (97 MB, valid HDF5 magic, MD5 verified), and activated the matching Apr 15 scaler (previous scaler preserved as `.pre-restore`). Left TorNet files, Platt JSON, and other h5s untouched. Pending: operator restart to pick up the restored weights.

**Shipped prevention code so this category of silent failure is impossible going forward** (models/tornado_ai.py):

- New instance attribute `_model_is_trained`: True iff weights loaded from disk, False on any fallback to `_build_model()`.
- Public method `is_model_trained()` for health endpoints.
- The old `except` block that silently fell back to an untrained model now logs at **CRITICAL** with an explicit recovery pointer. The Apr 24 00:43 corruption would have paged immediately under the new code.
- `predict()` now calls `_warn_if_untrained()` on entry — loud warning on the first 5 calls, heartbeat every 1000th after. Every prediction made against an untrained model annotates itself in the log.

**Tests.** New file `tests/test_untrained_model_guards.py` (11 tests): flag presence, init defaults, load success/failure semantics, CRITICAL log level, predict() wiring, warn throttle. Combined with S0-1: 27/27 passing in 0.27s.

**What the operator should see after the next restart:**

1. `Model loaded successfully (trained weights active)` — proves the restore worked.
2. `Platt calibrator REJECTED (a=-0.1363 outside [0.50, 2.00])` — S0-1's guardrail finally fires because `_load_model()` now reaches the Platt section.
3. No `UNTRAINED MODEL:` warnings — confirms we're running on real weights.

**Sprint 1 reassessment still needed.** Once predictions are running against a trained model, the 92.8% FAR baseline will move. Whether Sprint 1's 78% FAR target is ambitious, conservative, or just right can only be judged against real post-restore numbers. Re-baseline first, then adjust.

**Follow-up ticket (separate):** wire `is_model_trained()` into the `/health` endpoint so docker health-check fails fast on untrained fallback instead of reporting healthy while the model is absent.

## 2026-04-24 (late afternoon) — S0-1 verified live + P0 discovered: h5 model corruption

**S0-1 verified live in the production container.** Direct helper test inside calm-prediction-worker returned `_is_valid_platt(-0.1363, -1.2734) = False` and `_platt_bypass_enabled() = True`. The stale Platt calibrator on disk (a=-0.1363) would be rejected as designed; the bypass flag defaults to on. Guardrail is correct at the helper level.

**But the guardrail's log line never fired in the running app** — because a bigger problem masks it. The saved model file `/app/models/saved/tornado_ai_combined.h5` is corrupt (h5py error: `Unable to synchronously open file (bad object header version number)`). `_load_model()` bails via its outer `except` block before reaching the Platt loader, so execution never gets to my code in the failing path. File mtime is 2026-04-24 00:43 — corruption happened ~13 hours before today's restart.

**P0 implications.** Since `_build_model()` is the fallback, every restart since the corruption has been launching a **freshly-initialized ResNet50V2 with an untrained head**. The ML discriminator has been effectively absent. Predictions seen in logs (`prob=0.23`, `prob=0.30`, `prob=0.35`) cluster tightly in the narrow band characteristic of an untrained sigmoid; real detection has been carried by the physics-blend layer (CAPE/SRH/STP/SCP heuristics) and physics over-alerts without ML filtering.

**This reframes the FAR/CSI program.** A meaningful chunk of the 92.8% FAR may be caused by the missing ML model, not calibration. Sprint 1's calibration work assumes we're calibrating a trained model; calibrating an untrained one is meaningless. Sprint 1 targets may need revision once the model is restored.

**Filed as a P0 Asana ticket:** `[P0 BLOCKER] tornado_ai_combined.h5 corrupt — ML model running untrained` under Sprint 0. Recovery options in the ticket: (1) restore from `backup_pre_tornet_20260414_200330/`, (2) retrain from labeled events, (3) temporary physics-only weighting. Plus follow-up tickets for a healthcheck that fails fast on `_load_model` fallback and for Sprint 1 target reassessment after recovery.

## 2026-04-24 (afternoon) — tornado_ai.py restored + S0-1 re-applied

**Blocker cleared.** The truncation at line 1705 turned out to be caused by Edit-tool writes silently dropping tail bytes when targeting the mounted Windows workspace (each pass added my new content at the target site but lost trailing content, net byte count stayed similar so the corruption didn't look obvious).

**Recovery:** Fetched the clean HEAD version of `models/tornado_ai.py` (87,251 bytes, 1,715 lines) via `git show HEAD:models/tornado_ai.py`, re-applied all five S0-1 edits in memory, and wrote the result atomically in a single Python write. Final file: 90,133 bytes / 1,768 lines / 0 null bytes / parses cleanly. Tests still pass (16/16, 0.16s).

**Had to bypass `git checkout`** because the git index itself is separately corrupt (bad signature). `git show` and `git log` still work because they read the object database directly. Flagged as a follow-up on the blocker ticket: fix with `rm .git/index && git reset` from a clean terminal.

**Operator next step:** pycache couldn't be cleared from the sandbox (Windows permission denied). Before restarting, clear it locally:

```bash
Remove-Item -Recurse -Force models\__pycache__, tests\__pycache__   # PowerShell
# or: rm -rf models/__pycache__ tests/__pycache__                       # Git Bash / WSL
```

Then: `docker compose restart app worker` and tail logs for `Using raw sigmoid probability` (bypass active) or `Platt calibrator REJECTED` (if a stale `*_platt.json` is on disk — expected and correct).

## 2026-04-24 — Sprint 0 progress

**S0-1 Patch a=0.113 scaling bug — COMPLETE.** Code audit during implementation revealed the bug was subtler than the initial ticket described:

- `predict()` in `models/tornado_ai.py` correctly bypassed Platt (raw sigmoid shipped), but `predict_tornet()` at lines 497–499 applied Platt unconditionally whenever coefficients were loaded. Given the 6 TorNet inference fallbacks in the Apr 22–23 window, this path was silently applying the bad calibration on fallback predictions.
- `train_platt_calibrator()` accepted fits with only 10 samples — the original broken fit used 500, so even 500 was inadequate.

**Shipped:**
- `models/_platt_validation.py` — new module with `_is_valid_platt()` (rejects a ∉ [0.5, 2.0], NaN, Inf), `_platt_bypass_enabled()` (reads `CALM_PLATT_BYPASS`, defaults to bypassed), and constants `_PLATT_A_MIN`, `_PLATT_A_MAX`, `_PLATT_MIN_TRAIN_SAMPLES=200`.
- `models/tornado_ai.py` — loader validates before assigning; both `predict()` and `predict_tornet()` now gated on the bypass flag; train path rejects pathological fits and fits under 200 samples.
- `tests/test_platt_validation.py` — 16 tests, all passing (0.31s). No TF dependency.

**Behavior change risk:** near zero. Main `predict()` was already using raw sigmoid. Main change: `predict_tornet()` now matches that instead of silently applying stale Platt.

**Blocker surfaced during work (filed as separate Sprint 0 ticket):** `models/tornado_ai.py` is truncated at line 1705 mid-statement. `ast.parse()` fails on the file. Needs restoration from git. S0-1's tests are unaffected (they import the standalone helper module), but other Sprint 0 coding work in `tornado_ai.py` is blocked until repair.

## 2026-04-23 — Initial plan

- Master plan drafted (`CALM_FP_Mitigation_Plan.docx`).
- Detailed Sprint 1 plan drafted (`CALM_Sprint1_Plan.docx`) based on repo audit mapping calibration, validation, retrain, and stats-endpoint code paths.
- Sprint 1 reordered into three risk tiers with the Extreme-cutoff bump added as S1-0 quick win (Tier 1), config + CSI endpoint + shadow scaffold as Tier 2, isotonic-only calibration as Tier 3; frontend and auto-retrain trigger marked deferrable.
- Design Documentation folder organized with README index.
- Full sprint plan pushed to Asana as the CALMWeather.io project: program overview + 6 sprint parents (S0–S5) + 39 subtasks with acceptance criteria, owners, estimates, and file-level code references.

## How to use this file

- Add an entry any time a story is completed, scope shifts materially, or a blocker is surfaced.
- Keep entries actionable: what changed, why, and what it unblocks or blocks.
- Deep detail (file paths, line numbers, test output) goes here; the docx `Appendix B` change-log tables get a single-line sprint-level summary at sprint close.
