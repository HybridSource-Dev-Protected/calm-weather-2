# CALM Design Preview: Operational Tornado Risk Interface

This README documents the `design-preview` portion of CALM and explains how it fits into the larger tornado prediction system. It is written from the perspective of an operational meteorology workflow: what the interface is trying to show, where the data comes from, how the tornado-analysis pieces connect, and where the project should improve before being treated as decision-support software.

CALM should be read as an experimental tornado risk assessment and visualization system, not as an official warning product. Official warning authority remains with the National Weather Service, Storm Prediction Center, local WFOs, and emergency management channels.

## Executive Summary

The main design element lives in `design-preview/index.html`. It is a standalone browser UI built as a large single-file React application. It renders the most polished operational view of CALM: a live map, prediction panel, NWS alert panel, storm detail view, radar products, environmental indices, SPC outlooks, model statistics, and push-notification controls.

The preview is not just a static mockup. It is served by `blueprints/preview_bp.py` at `/preview` and consumes live backend data through `/api/preview/...` endpoints plus several main app endpoints. The preview endpoints reshape the backend's prediction, alert, validation, radar, and statistics data into the simpler data contract expected by the design UI.

At a system level, CALM combines:

- A Flask/FastAPI-compatible Python backend in `app.py`
- A TensorFlow tornado model in `models/tornado_ai.py`
- Radar and velocity processing utilities in `utils/`
- SQLite persistence in `tornado_predictions.db`
- Optional Redis caching for cross-worker freshness
- A Docker/nginx deployment path
- A production React/Vite frontend in `frontend/`
- A high-fidelity design preview in `design-preview/`

The system's meteorological goal is to surface short-fuse tornado risk by blending radar signals, environmental ingredients, NWS alert context, and validation history. Its strongest existing idea is not one single model output, but the pairing of probability, storm-scale radar evidence, and post-event verification.

## Important Project Files

| Path | Role |
|---|---|
| `design-preview/index.html` | Main design-preview UI. Single-file React application using Leaflet, live radar frames, NWS polygons, prediction cards, detail views, stats, push controls, and map tools. |
| `design-preview/dev-storm.html` | Development storm view or alternate preview artifact. Useful for experimentation without changing the main preview. |
| `blueprints/preview_bp.py` | Flask blueprint that serves `/preview`, `/dev/storm`, preview data APIs, push endpoints, radar-snapshot links, local storm reports, shelters, alert details, and prediction details. |
| `app.py` | Main backend. Holds most routes, prediction scanning, NWS alert ingestion, radar endpoints, HRRR/Open-Meteo meteorological calculations, validation, statistics, historical tornado APIs, and model management. |
| `models/tornado_ai.py` | TensorFlow model wrapper. Loads trained model files, applies weather-feature scaling, Platt calibration, TorNet radar branch if available, uncertainty/diagnostic logic, and prediction methods. |
| `utils/radar_processor.py` | Radar-processing helper for mesocyclone, hook echo, storm motion, and rotation metrics from reflectivity/velocity arrays. |
| `utils/prediction_worker.py` | Lightweight polling worker. Calls backend HTTP endpoints for prediction refreshes, alert refreshes, validation, SPC fetch, and false-positive cohort refresh. |
| `frontend/src/` | Production React/Vite frontend, split into maintainable components. This appears to overlap conceptually with the single-file design preview. |
| `docs/FP-COHORT-SCHEMA.md` | False-positive cohort schema for later model improvement and hard-negative retraining. |
| `docs/TORNET-TRAINING.md` | TorNet training notes and model-data alignment caveats. |
| `tests/` | Existing offline-focused tests for health, model status, sample predictions, API behavior, geometry, Platt validation, radar processor, TorNet inference, and untrained-model guards. |

## How The Design Preview Is Served

The preview is registered in `app.py`:

```python
from blueprints.preview_bp import preview_bp, send_push_for_prediction
app.register_blueprint(preview_bp)
```

The blueprint serves the preview HTML:

- `GET /preview`
- `GET /preview/`
- `GET /dev/storm`
- `GET /dev/storm/`

`/preview` sends `design-preview/index.html` directly. This means the design preview runs inside the same backend origin as the data APIs, so the browser can call relative URLs like `/api/preview/data/predictions` without CORS complications.

## How The Preview UI Works

`design-preview/index.html` is a single large React application embedded in an HTML file. It defines its components inline rather than importing modules from `frontend/src`.

Major UI responsibilities include:

- Top navigation and status bar
- Operational map screen
- Prediction and alert side panel
- Detail screen for a selected prediction or NWS alert
- Stats screen
- About screen
- Push notification opt-in/out controls
- User-location support
- Radar frame animation
- SPC outlook rendering
- NWS polygon rendering
- Storm cell and storm ETA inspection
- Environmental index panels
- NEXRAD reflectivity, storm-relative velocity, sounding, and hodograph imagery

The map layer is built around Leaflet. It uses Carto basemaps, RainViewer radar tiles, NWS alert polygons, SPC outlook polygons, prediction markers, and optional radar-velocity couplet indicators.

### Main Preview Components

The single-file preview defines several important functions and components:

| Component/function | Purpose |
|---|---|
| `LiveRadarMap` | Leaflet map container. Handles basemap, RainViewer radar animation, prediction markers, NWS polygons, SPC outlooks, click inspection, and radar-velocity couplet rings. |
| `StormPanel` | Sidebar/panel for active CALM predictions, NWS alerts, and saved/favorite locations. |
| `AlertOverlay` | High-visibility overlay for active warnings. |
| `AlertsScreen` | Full alert-list view with filtering and proximity logic. |
| `DetailScreen` | Deep view for a selected prediction or alert. Pulls details, radar products, indices, LSRs, shelters, and storm timing. |
| `StatsScreen` | Model and event-verification view based on preview stats endpoint. |
| `MapTimeline` | Radar animation controls and frame scrubber. |
| `MapControls` | Zoom/location controls and map actions. |
| `parseMotLoc`, `projectPos`, `headingDir` | Parses NWS `TIME...MOT...LOC` text and projects storm motion. |

The preview also contains mock prediction and alert objects. These are used when live data is unavailable or when the UI is being viewed as a design artifact.

## Preview Data Flow

The preview gets its data from two kinds of endpoints:

1. Preview-specific endpoints in `blueprints/preview_bp.py`
2. Main backend endpoints in `app.py`

### Preview-Specific Endpoints

| Endpoint | Use |
|---|---|
| `GET /api/preview/data/predictions` | Returns active predictions reshaped for the design panel and map. Reads Redis `calm:predictions` first, then recent SQLite predictions. Filters low-risk and expired predictions. |
| `GET /api/preview/data/alerts` | Returns active NWS alerts reshaped for the design. Fetches NWS active alerts and enriches SPC watch polygons through Iowa State Mesonet when NWS geometry is missing. |
| `GET /api/preview/data/stats` | Returns model accuracy and recent SPC report rows for the Stats screen. Reads SQLite and caches the expensive spatial matching for 10 minutes. |
| `GET /api/preview/data/prediction/<id>` | Returns one prediction detail row with richer meteorological fields and snapshot links. |
| `GET /api/preview/data/alert/<id>` | Returns one alert detail object. |
| `GET /api/preview/radar-snapshot/<pred_id>/<kind>` | Serves stored reflectivity or SRV snapshot image for a prediction. |
| `GET /api/preview/data/lsr` | Gets nearby local storm reports for a selected location. |
| `GET /api/preview/data/shelters` | Gets nearby shelter data for a selected point. |
| `GET /api/preview/push/vapid-key` | Returns VAPID public key for browser push notifications. |
| `POST /api/preview/push/subscribe` | Saves a browser push subscription. |
| `POST /api/preview/push/unsubscribe` | Removes a push subscription. |
| `POST /api/preview/push/location` | Stores subscriber latitude/longitude for future distance filtering. |

### Main Backend Endpoints Used By The Preview

| Endpoint | Use |
|---|---|
| `GET /api/tornado/predictions` | Main prediction payload. The worker and backend cache warmer use this to populate prediction cache. |
| `GET /api/weather/alerts` | NWS alert fetch and cache. |
| `GET /api/rainviewer/frames` | Radar animation frame metadata. |
| `GET /api/rainviewer/tile/<path>` | Proxied RainViewer radar tiles. |
| `GET /api/spc/outlook?day=1` | SPC convective outlook GeoJSON. |
| `GET /api/tornado/indices/json?lat=...&lon=...` | Environmental indices at a map point or selected storm. |
| `GET /api/tornado/nexrad?lat=...&lon=...` | NEXRAD reflectivity image near a point. |
| `GET /api/tornado/nexrad-srv?lat=...&lon=...` | NEXRAD storm-relative velocity image near a point. |
| `GET /api/tornado/sounding?lat=...&lon=...` | Sounding image. |
| `GET /api/tornado/hodograph?lat=...&lon=...` | Hodograph image. |
| `GET /api/tornado/storm-cells` | Nearby storm-cell information. |
| `GET /api/tornado/storm-eta` | Estimated arrival timing for storm motion. |

## Prediction Pipeline

The operational prediction path is concentrated in `app.py`.

The system is designed so normal user requests do not start expensive prediction scans. A cache warmer or worker starts scans, while users receive the most recent complete cached result. This is the right architectural instinct for severe-weather software because latency and backend saturation matter during active events.

### Prediction Refresh Loop

`utils/prediction_worker.py` runs a repeated cycle:

1. Waits for `/health`
2. Calls `/api/tornado/predictions?batch=all`
3. Calls `/api/weather/alerts`
4. Periodically calls `/api/internal/spc-fetch`
5. Periodically calls `/api/internal/validate`
6. Periodically calls `/api/internal/fp-cohort-refresh`
7. Sleeps for `WORKER_REFRESH_SECONDS`, default 300 seconds

`app.py` also contains a prediction cache warmer with dynamic cadence:

- About 5 minutes during quiet conditions
- About 2 minutes when active warnings/watches are present

The backend uses Redis locks such as `calm:scan_lock` and `calm:scan_in_progress` to avoid multiple workers doing the same expensive scan at the same time.

### User-Facing Prediction Behavior

`GET /api/tornado/predictions`:

- Reads Redis cache first, unless called from the warmer context
- Falls back to in-memory cache
- Returns stale complete results while a new scan is running
- Includes `scan_complete` so the frontend can show loading state
- Avoids overwriting complete results until the new scan finishes

This is important. In meteorological operations, an old complete analysis is usually preferable to a half-built or blank display, as long as the UI clearly communicates age/staleness.

## Meteorological Inputs

CALM pulls or computes several ingredients associated with tornadic potential:

- CAPE
- 0-1 km SRH
- 0-3 km helicity
- bulk shear
- storm motion
- temperature
- dewpoint
- relative humidity
- pressure
- precipitable water
- lapse rate
- STP
- SCP

The code includes data paths for:

- HRRR-derived point indices and grid overlays
- RAP fallback logic
- Open-Meteo pressure-level profiles
- Open-Meteo surface hourly fallback
- RainViewer radar animation
- NEXRAD products
- NWS alerts
- SPC outlooks and tornado reports
- IEM SPC watch geometry enrichment

From a meteorological standpoint, this is a useful multi-source design. Tornado risk is rarely well represented by one scalar alone. The interface should keep showing ingredients, radar context, and official warning products alongside the model probability.

## Model Architecture

`models/tornado_ai.py` describes a dual-branch model:

- Radar-image branch, historically based on ResNet50V2
- Weather-feature branch using a 12-feature meteorological vector
- Combined model producing tornado probability and severity-like outputs
- StandardScaler/metadata persistence for weather features
- Optional Platt scaling calibration
- Optional TorNet-trained radar branch if available
- Diagnostic guards for corrupted/non-finite model outputs
- Explicit state for trained vs untrained model fallback

The model files live under `models/saved/`, including combined, radar, weather, scaler, Platt, and TorNet-related artifacts.

The project also documents TorNet training in `docs/TORNET-TRAINING.md`. That documentation correctly notes an important domain-shift issue: TorNet is full polarimetric NEXRAD data, while some operational inference paths use RainViewer-style imagery. That difference matters. A radar model trained on one product family may not transfer cleanly to another without careful validation.

## Radar Analysis

`utils/radar_processor.py` provides classical radar-pattern analysis:

- Mesocyclone detection from velocity gradients
- Hook echo detection from reflectivity morphology and curvature
- Storm-motion estimation
- Rotation metrics

The backend also has operational concepts around:

- Vrot override
- TDS detection flag
- Vrot quality
- Radar site and range
- Inbound/outbound couplet points
- Reflectivity/SRV snapshots at prediction time

The design preview visualizes radar-velocity override predictions by drawing a ring around the couplet midpoint and inbound/outbound gate markers. This is meteorologically valuable because it distinguishes "environment says tornado possible" from "radar has direct rotational evidence."

## Validation And Verification

The project has a meaningful verification direction:

- Predictions are logged to SQLite
- SPC tornado reports are fetched/stored
- NWS tornado warnings are backfilled/stored
- Predictions are validated against reports
- Metrics include POD, FAR, CSI, bias, calibration, lead time, and false negatives
- A false-positive cohort table supports later hard-negative retraining

This is one of the strongest aspects of the project. Tornado ML systems should be judged by hit rate, false-alarm burden, lead time, spatial error, calibration, and regime-specific behavior, not by a generic accuracy number.

Existing validation notes mention:

- Same-day predictions are not validated because SPC reports lag
- Historical match radius is currently broad
- False-positive cohorts are grouped by region, time of day, risk tier, ingredients, and TorNet availability

## Deployment Shape

Docker Compose defines four services:

- `app`: Python backend served through uvicorn on port 5000
- `worker`: lightweight prediction/validation polling worker
- `nginx`: static frontend and reverse proxy on ports 80/443
- `redis`: shared cache and locks

The Docker setup mounts the repo into `/app`, stores data in a named volume, and mounts `data/tornet` for TorNet data access.

Local development can also run through:

```bash
python app.py
```

The production React frontend can run through:

```bash
cd frontend
npm install
npm run dev
```

The design preview is reached through the backend at:

```text
http://localhost:5000/preview
```

or through nginx if the full stack is running.

## Current Strengths

The project already has several strong foundations:

- The preview UI treats tornado risk as a geospatial operational workflow, not a simple dashboard.
- The backend avoids user-triggered expensive scans and serves cached complete analyses during refreshes.
- NWS alerts, SPC outlooks, radar, model predictions, and environmental ingredients are shown together.
- The system has explicit verification logic instead of relying on model confidence alone.
- The false-positive cohort concept is exactly the right path for reducing nuisance alerts.
- Vrot/couplet metadata gives the interface a way to separate model-only risk from direct radar evidence.
- The project has tests for health, model loading state, API behavior, Platt validation, TorNet inference, and untrained-model safeguards.
- The design preview recognizes the importance of warning polygons, watch polygons, storm motion, local storm reports, and lead-time context.

## Areas For Improvement

The following recommendations are intentionally meteorology-first. They focus on making the system more trustworthy for tornado analysis, not just cleaner as software.

### 1. Separate "Tornado Probability" From "Actionable Alert Urgency"

The UI currently uses model probability, risk labels, and warning-like visual language very close together. That can be powerful, but it can also confuse users into treating CALM as an official warning source.

Recommended improvement:

- Keep model probability as "experimental CALM probability"
- Keep NWS warnings/watches visually distinct and labeled as official
- Add an explicit "basis" field for every CALM prediction:
  - Environment-only
  - Radar rotation detected
  - NWS warning overlap
  - SPC outlook overlap
  - Multi-signal agreement
- Rank user urgency from signal agreement, not probability alone

### 2. Tighten Spatial And Temporal Verification

The current validation documentation references broad matching such as 100 km and multi-hour windows. That is useful during early development, but it can over-credit spatially vague forecasts and blur storm-scale performance.

Recommended improvement:

- Track multiple verification windows side by side:
  - 20 km / 60 minutes for storm-scale warnings
  - 40 km / 120 minutes for mesoanalysis products
  - 100 km / 4 hours only for broad exploratory verification
- Store lead time using first valid prediction time, not repeated refreshed detections
- Validate by storm object when possible, not just point distance
- Report spatial error distribution, not just hit/miss

### 3. Add Regime-Based Skill Metrics

Tornado false alarms and misses behave very differently by region and storm mode. A single FAR/POD number can hide whether the model works in the Plains but struggles in the Southeast, cool season, tropical cyclone environments, QLCS events, or low-CAPE/high-shear setups.

Recommended improvement:

- Break metrics out by:
  - Plains supercells
  - Southeast cool-season low-CAPE/high-shear
  - QLCS/linear convection
  - Tropical cyclone tornado environments
  - High-plains inverted-v/high-base storms
  - Nocturnal events
- Add region/season/time-of-day stratification to the Stats screen.
- Use the false-positive cohort to identify recurring false-alarm regimes.

### 4. Improve Radar Domain Alignment

The TorNet documentation correctly calls out domain shift between TorNet polarimetric NEXRAD data and operational RainViewer imagery. This is a high-priority scientific issue.

Recommended improvement:

- Prefer NEXRAD Level II/III-derived fields for model inference when using a TorNet-trained radar branch.
- Preserve physical radar variables separately:
  - Reflectivity
  - Velocity
  - Spectrum width
  - ZDR
  - CC
  - KDP
- Avoid reducing radar input to RGB-style imagery when the model is expected to learn meteorological structure.
- Add site/range/elevation metadata into the radar branch or post-processing logic.

### 5. Treat Vrot With Range, Beam Height, And Sampling Quality

The project already stores Vrot, radar site, range, quality, and couplet points. That is the right direction. Tornado analysis depends strongly on radar geometry.

Recommended improvement:

- Add beam height above radar level and estimated height above ground level.
- Flag cases where the lowest beam overshoots the boundary layer.
- Penalize or qualify Vrot at long range.
- Store gate-to-gate distance and azimuthal shear where available.
- Distinguish compact gate-to-gate couplets from broad mesocyclonic rotation.

### 6. Add Storm Mode Classification

The preview has storm-cell and motion concepts, but the model would benefit from explicit storm mode.

Recommended improvement:

- Classify cells as discrete supercell, cluster, QLCS/line, embedded circulation, or messy convection.
- Use reflectivity morphology and object tracking to prevent supercell-tuned thresholds from overfiring in linear convection.
- Show storm mode in the prediction detail panel.
- Include storm mode in validation and false-positive cohort tables.

### 7. Improve Environmental Ingredient Transparency

The interface shows CAPE, SRH, shear, STP, SCP, lapse rate, and related fields. That is good. The next step is to communicate whether the environment is genuinely tornado-favorable or merely severe-thunderstorm-favorable.

Recommended improvement:

- Add LCL height where available.
- Add 0-1 km shear separately from 0-6 km bulk shear.
- Add effective-layer SRH, effective bulk shear, and MLCAPE/MUCAPE distinction.
- Show CIN and convective inhibition caveats.
- Show data source and valid time for each ingredient.
- Warn when ingredients come from fallback sources rather than HRRR/RAP.

### 8. Strengthen Watch/Warning Polygon Handling

The preview correctly handles missing NWS geometry for SPC watches by enriching through IEM. This is operationally important because watch geometry is often not directly present in the NWS active-alert geometry.

Recommended improvement:

- Store the enriched watch polygon in cache with the source and fetch time.
- Show when geometry is official NWS geometry vs IEM-derived SPC watch geometry.
- Add validation for malformed/missing polygons.
- Avoid convex-hull fallbacks for watches when exact SPC watch polygons are available.

### 9. Create A Clear Data Freshness Model

During severe weather, stale data can be dangerous if users do not notice it. The backend already tracks cache time and stale states, but the UI should make freshness impossible to miss.

Recommended improvement:

- Show separate freshness clocks for:
  - CALM predictions
  - NWS alerts
  - Radar frames
  - SPC outlook
  - HRRR/environmental indices
- Color-code stale states conservatively.
- Never let a high-risk card look current if its source data is outside its valid window.

### 10. Move The Design Preview Toward Component Parity

The preview is impressive but lives as a huge single HTML file. The production frontend already has a component structure in `frontend/src`. Maintaining both will become difficult.

Recommended improvement:

- Decide whether `design-preview/index.html` is a prototype or the source of truth.
- If it is the source of truth, migrate it into React/Vite components.
- If it is a prototype, document which production components should inherit each feature.
- Keep data contracts shared between preview and production frontend.

### 11. Expand Tests Around Meteorological Edge Cases

The existing test set is a good base. It should grow toward high-impact weather scenarios.

Recommended improvement:

- Add tests for:
  - Low-CAPE/high-shear Southeast tornado setup
  - High-CAPE/low-shear false-alarm setup
  - Tropical cyclone tornado setup
  - Long-range radar velocity degradation
  - Missing NWS polygon geometry
  - Watch-number extraction variants
  - Stale prediction expiry
  - Vrot override gating
  - Same-day SPC report lag

### 12. Add Human Forecast Context

Tornado prediction is not only a numerical problem. SPC outlooks, mesoscale discussions, WFO warning text, and observed storm evolution all matter.

Recommended improvement:

- Ingest SPC mesoscale discussions.
- Highlight whether a prediction is inside an SPC categorical risk area.
- Highlight whether a prediction is inside a tornado watch.
- Extract storm motion from warning text when present, but fall back to tracked object motion.
- Add a human-readable "forecast reasoning" field that cites which ingredients and radar signatures contributed.

## Suggested Documentation Split

This README explains the design-preview layer. Longer-term, documentation would be easier to maintain if split like this:

- `README.md`: project overview and quick start
- `docs/ARCHITECTURE.md`: backend/frontend/data architecture
- `docs/METEOROLOGY.md`: tornado ingredients, indices, radar concepts, limitations
- `docs/VERIFICATION.md`: POD/FAR/CSI/lead-time methodology
- `docs/DATA-SOURCES.md`: NWS, SPC, HRRR, RAP, Open-Meteo, RainViewer, NEXRAD, IEM
- `design-preview/README.md`: preview-specific UI and endpoint contract

## Operational Caveats

CALM should be treated as experimental decision support.

Known caveats from the current structure:

- SPC storm reports are delayed and may be revised.
- Same-day validation can mislabel true events as false alarms if reports have not arrived.
- Broad spatial matching can inflate perceived skill.
- Radar model domain shift can reduce reliability.
- Environmental fallbacks may produce materially different values than HRRR/RAP.
- NWS API outages or slowdowns can occur during active severe weather.
- SQLite is workable for development but may become a bottleneck under high concurrency.
- Push notifications are currently kill-switched in the preview blueprint because of false-positive concerns.

## Practical Next Priorities

If I were prioritizing this project as a tornado-analysis tool, I would focus on:

1. Define a trustworthy prediction validity model: issue time, valid-until time, source freshness, and stale-state UI.
2. Tighten verification into multiple spatial/temporal windows and storm-mode buckets.
3. Align radar model training and inference around the same NEXRAD-derived variables.
4. Add beam-height/range-aware Vrot quality controls.
5. Migrate the design preview into maintainable frontend components or clearly mark it as prototype-only.
6. Make official NWS/SPC products visually and semantically distinct from experimental CALM outputs.
7. Add regime-specific false-positive analysis for Southeast, QLCS, tropical, nocturnal, and high-CAPE/low-shear cases.

The project has the bones of a serious severe-weather analysis platform. The key next step is discipline: tighter verification, clearer source labeling, radar-domain consistency, and stronger separation between experimental ML guidance and official warning information.
