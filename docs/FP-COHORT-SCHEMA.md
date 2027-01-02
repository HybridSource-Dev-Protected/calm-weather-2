# FP Cohort — Schema Reference

Status: **v1** (Sprint 0, S0-4). Owner: Data.

## Purpose

A daily-refreshed, tagged dataset of validated false positives with their
environmental context, region, time-of-day, risk tier, and TorNet-availability
flag. This is the raw material Sprint 4 retraining (hard-negatives path) will
consume, and it's what Sprint 5's shadow-deployment evaluation joins against
for per-region / per-tier FAR tracking.

## Source of truth

`fp_cohort` is a **materialized table** populated nightly by
`utils/fp_cohort.refresh_fp_cohort()` from three existing tables:

- `predictions` — the raw model output plus the environmental state that was
  captured at prediction time (CAPE, SRH, STP, SCP, lapse rate, 0–1 km SRH).
- `validation_results` — the TP/FP/FN label from NWS-report matching
  (100 km / ±4 h radius today; Sprint 3 tightens this).
- `spc_reports` — only consulted to confirm an FP truly had no matching
  tornado nearby (redundant with `validation_outcome='false_alarm'` but kept
  as a belt-and-braces check).

Source query is reproducible — a full rebuild from scratch is just
`refresh_fp_cohort(rebuild=True)`.

## Columns

| Column             | Type      | Source                              | Notes                                                                 |
|--------------------|-----------|-------------------------------------|-----------------------------------------------------------------------|
| `prediction_id`    | TEXT PK   | predictions.id                      | Stable join key back to the original prediction row.                  |
| `prediction_time`  | TEXT      | predictions.prediction_time         | ISO 8601 UTC. Time the prediction was issued.                         |
| `validated_at`     | TEXT      | validation_results.validated_at     | When the validation labeled it FP.                                    |
| `lat`              | REAL      | predictions.lat                     | Decimal degrees.                                                      |
| `lon`              | REAL      | predictions.lon                     | Decimal degrees.                                                      |
| `state`            | TEXT      | derived (lat/lon → state)           | 2-letter USPS code. NULL if outside CONUS + AK/HI.                    |
| `nws_region`       | TEXT      | derived (state → NWS region)        | One of: Plains, South, Southeast, Midwest, Northeast, West, Other.    |
| `location_label`   | TEXT      | predictions.location                | Human-readable label as stored at prediction time.                    |
| `hour_utc`         | INTEGER   | derived (prediction_time hour UTC)  | 0-23.                                                                 |
| `time_of_day`      | TEXT      | derived (hour_utc bucket)           | overnight (0-5), morning (6-11), afternoon (12-17), evening (18-23).  |
| `risk_tier`        | TEXT      | predictions.risk_level              | extreme / high / moderate / low. Matches the tier-based thresholds.   |
| `probability`      | REAL      | predictions.probability             | Raw model probability (pre-calibration once S1 ships).                |
| `confidence_rating`| TEXT      | predictions.confidence_rating       | HIGH / MEDIUM / LOW text label as stored.                             |
| `cape`             | INTEGER   | predictions.cape                    | J/kg.                                                                 |
| `helicity`         | INTEGER   | predictions.helicity                | 0-3 km storm-relative helicity, m²/s².                                |
| `srh_01km`         | REAL      | predictions.srh_01km                | 0-1 km SRH, m²/s². Added in S0 telemetry work; may be NULL on old rows. |
| `shear_text`       | TEXT      | predictions.shear                   | Text representation (legacy column); parse with `_parse_shear()`.     |
| `stp`              | REAL      | predictions.stp                     | Significant Tornado Parameter.                                        |
| `scp`              | REAL      | predictions.scp                     | Supercell Composite Parameter.                                        |
| `lapse_rate`       | REAL      | predictions.lapse_rate              | 700–500 mb lapse rate, °C/km.                                         |
| `tornet_available` | BOOLEAN   | predictions.tornet_available        | **1** if the TorNet radar branch was used for this prediction. **0** if it fell back to HRRR-only. **NULL** for rows before this column was added (S0-4 / 2026-04-24). |
| `distance_error_km`| REAL      | validation_results.distance_error_km| Distance to the nearest SPC report considered during validation. NULL if nothing in range. |
| `validation_outcome`| TEXT     | predictions.validation_outcome      | Always `false_alarm` in this cohort by definition, but kept so the cohort is self-describing. |
| `cohort_built_at`  | TEXT      | refresh job                         | ISO 8601 UTC timestamp of the refresh run that produced this row.     |

### Indexes

- `idx_fp_cohort_state` on `(state)`
- `idx_fp_cohort_nws_region` on `(nws_region)`
- `idx_fp_cohort_tier` on `(risk_tier)`
- `idx_fp_cohort_prediction_time` on `(prediction_time)` — for time-range queries from the notebook.
- `idx_fp_cohort_tornet` on `(tornet_available)`

## Refresh cadence

- Triggered by the existing polling worker (`utils/prediction_worker.py`)
  via `POST /api/internal/fp-cohort-refresh`.
- Default interval: **once per 24 h** (env: `FP_COHORT_INTERVAL_SECONDS`,
  default 86400).
- Incremental by default — only adds rows for `prediction_id`s not yet in
  `fp_cohort`. Pass `?rebuild=1` to drop and rebuild from scratch.

## Backfill semantics

- Historical predictions from before 2026-04-24 will have
  `tornet_available = NULL` because the explicit flag was added in S0-4.
  S4 retraining will need to either treat NULL as "unknown" (drop) or infer
  from `radar_ref_path IS NOT NULL AND prediction_time > <tornet deploy>`.
  Decision deferred to S4.
- `state` / `nws_region` are always re-derived on refresh, so lookup-table
  updates (adding a state polygon, re-mapping a state to a different NWS region)
  take effect on the next refresh without a manual backfill.

## NWS region mapping

Roughly aligned to NWS climatological regions for tornado studies. Not
identical to NOAA's official 9-region split — simplified to match how the
program planning documents talk about "Plains" vs "Southeast" etc.

| NWS region   | States                                                          |
|--------------|-----------------------------------------------------------------|
| Plains       | KS, NE, OK, ND, SD, TX, IA, MO                                  |
| South        | AR, LA, MS, AL                                                  |
| Southeast    | GA, FL, SC, NC, TN, KY, VA, WV                                  |
| Midwest      | IL, IN, OH, MI, WI, MN                                          |
| Northeast    | PA, NY, NJ, CT, RI, MA, VT, NH, ME, DE, MD, DC                  |
| West         | CA, OR, WA, NV, AZ, NM, UT, CO, ID, MT, WY                      |
| Other        | AK, HI, any point outside CONUS                                 |

Source of truth lives in `utils/region_lookup.py::NWS_REGION_BY_STATE`.

## Known limitations

1. **100 km match radius inflates FP count.** Current validation labels a
   prediction FP when no SPC report is within 100 km / ±4 h. Sprint 3's
   spatial dedup work tightens this toward 20 km. When that ships, this
   table will need a rebuild — the `cohort_built_at` column makes the
   before/after comparison tractable.
2. **No CA coverage pre-2026 in training data.** The program plan explicitly
   calls out CA orographic gap. The cohort will surface CA FPs (they exist
   in the DB) but Sprint 4 will need augmented positives from elsewhere,
   not this cohort.
3. **Environment fields can be NULL** on old predictions. The cohort carries
   them through as-is; downstream consumers should `WHERE cape IS NOT NULL`
   or equivalent when a feature is required.

## Sample queries

See `notebooks/fp_cohort_analysis.ipynb`. The must-haves live there:
- Top-5 FP environments (by CAPE × SRH bucket)
- Regional heatmap of FP density
- Diurnal pattern (hour-of-day FP density)
- TorNet-on vs TorNet-off FP rate (once the flag has 7+ days of data).

## Change log

| Date       | Change                                                         |
|------------|----------------------------------------------------------------|
| 2026-04-24 | v1 — initial cut for S0-4. Added `tornet_available` to predictions. |
