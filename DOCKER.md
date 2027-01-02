# Running CALM in Docker

Complete setup guide for running CALM on any machine with Docker.

---

## Prerequisites

- [Docker](https://docs.docker.com/get-docker/) 24+
- [Docker Compose](https://docs.docker.com/compose/install/) v2 (`docker compose` not `docker-compose`)
- Git
- 4 GB RAM minimum (model loads ~2–3 GB on first prediction)
- 10 GB disk (base image + model weights + data volumes)

---

## 1. Clone and enter the repo

```bash
git clone https://github.com/darkmatter91/calmweatherio.git
cd calmweatherio
```

---

## 2. Create your `.env` file

Copy the template and fill in real values. Compose loads `.env` automatically.

```bash
cp .env.example .env   # if the example exists, or create from scratch:
```

Minimum `.env` for a working stack:

```env
# ── Required ──────────────────────────────────────────────────────────────────

# Web Push (VAPID) — generate once and keep it secret.
# Generate with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
VAPID_FERNET_KEY=your-fernet-key-here

# Admin endpoints (/api/admin/*). Set any strong random string.
# Required for POST /api/admin/fit-temperature-scaler and other admin routes.
# Without this, all admin endpoints return 503.
ADMIN_TOKEN=change-me-to-a-strong-random-string

# ── Push notifications (optional until iOS/web push goes live) ────────────────

# Set to 1 to enable Expo push dispatch. Leave 0 until APNs is configured.
CALM_PUSH_ENABLED=0

# ── Model training (optional) ─────────────────────────────────────────────────

# Gate the POST /api/model/train endpoint. Leave unset to disable training via API.
# MODEL_TRAIN_TOKEN=another-strong-secret

# ── TorNet radar branch (optional) ───────────────────────────────────────────
# Only needed if you have TorNet dataset files locally.
# TORNET_ROOT=/path/to/tornet/data/on/host
```

> **Note:** `.env` is gitignored. Never commit it.

---

## 3. Choose your stack

### Option A — Full stack (recommended)

Runs: Flask app + Uvicorn · Prediction worker · Redis · Nginx (port 80/443)

```bash
docker compose up --build
```

- UI: **http://localhost** (via Nginx on port 80)
- App health: `curl http://localhost/health`
- The `app` container is only exposed internally; Nginx fronts all traffic.

### Option B — Simple (app only, no Nginx/Redis/worker)

For quick local testing. No background prediction worker runs.

```bash
docker compose -f docker-compose.simple.yml up --build
```

- UI: **http://localhost:5000** (direct)

---

## 4. First-run verification

After the stack is up, confirm the model loaded:

```bash
# App is healthy
curl http://localhost/health

# Model is loaded and making predictions
curl http://localhost/api/model/status | python -m json.tool

# Prediction worker is running (full stack only)
curl http://localhost/api/tornado/predictions | python -m json.tool
```

Expected `model/status` response includes:
```json
{
  "model_trained": true,
  "tornet_available": true,
  ...
}
```

The first prediction cycle fires within 5 minutes of startup (controlled by `WORKER_REFRESH_SECONDS`, default 300).

---

## 5. Enable HTTPS (production)

1. Place your certificate and key in `nginx/ssl/`:
   ```bash
   mkdir -p nginx/ssl
   # Production: copy your cert + key
   cp /path/to/cert.crt nginx/ssl/certificate.crt
   cp /path/to/private.key nginx/ssl/private.key
   ```
   Or generate a self-signed cert for local testing:
   ```bash
   openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
     -keyout nginx/ssl/private.key \
     -out nginx/ssl/certificate.crt \
     -subj "/CN=localhost"
   ```

2. Restart nginx:
   ```bash
   docker compose restart nginx
   ```

3. Open **https://localhost** (accept the self-signed warning in the browser).

---

## 6. Data persistence

| What | Where | Notes |
|---|---|---|
| SQLite database | `calm_tornado_data` Docker volume | Predictions, validation results, calibration samples, push tokens |
| Model weights | `./models/saved/` (bind-mount) | `.h5` files tracked in git (not `.gitignore`d) |
| TorNet data | `./data/tornet/` (bind-mount) | Large — not included in repo |
| Logs | `json-file` driver, 10 MB × 3 files per container | `docker logs calm-tornado-prediction` |

The database is **auto-initialised** on first startup — no migration step needed.

To back up the database from a running container:
```bash
docker exec calm-tornado-prediction \
  sqlite3 tornado_predictions.db ".backup /tmp/backup.db"
docker cp calm-tornado-prediction:/tmp/backup.db ./backup-$(date +%Y%m%d).db
```

---

## 7. Key environment variables

All have sensible defaults except `VAPID_FERNET_KEY` and `ADMIN_TOKEN`.

| Variable | Default | Description |
|---|---|---|
| `VAPID_FERNET_KEY` | **required** | Fernet key for web push VAPID signing |
| `ADMIN_TOKEN` | — | Enables `/api/admin/*` endpoints (set or they return 503) |
| `CALM_PUSH_ENABLED` | `0` | Set to `1` to enable Expo push dispatch |
| `MODEL_TRAIN_TOKEN` | — | Enables `POST /api/model/train` (unset → endpoint returns 503, same pattern as `ADMIN_TOKEN`) |
| `CALM_RETRAIN_DISABLED` | `false` | Set `true` to freeze auto-retraining |
| `CALM_PLATT_BYPASS` | `true` | Set `false` to enable temperature scaler (calibration_samples must accumulate ~30 days first) |
| `TORNET_ROOT` | `/app/data/tornet` | Path to TorNet dataset inside the container |
| `WORKER_REFRESH_SECONDS` | `300` | Prediction scan interval (5 min) |
| `VALIDATION_INTERVAL_SECONDS` | `3600` | SPC match + label interval (1 hr) |
| `SPC_FETCH_INTERVAL_SECONDS` | `21600` | SPC tornado report download interval (6 hr) |
| `RETRAIN_MIN_SAMPLES` | `100` | Minimum labeled events before auto-retrain fires |
| `FOCAL_LOSS_GAMMA` | `0` | Focal loss gamma (0 = standard BCE; keep at 0) |
| `DB_PATH` | `tornado_predictions.db` | SQLite database path inside container |
| `REDIS_URL` | `redis://redis:6379/0` | Redis connection (full stack only) |

---

## 8. Common operations

**Restart just the app (picks up code changes via bind-mount):**
```bash
docker compose restart app
```

**Restart just the prediction worker:**
```bash
docker compose restart worker
```

**View live app logs:**
```bash
docker logs -f calm-tornado-prediction
```

**Trigger a prediction cycle manually:**
```bash
curl -X GET http://localhost/api/tornado/predictions
```

**Trigger Platt temperature scaler refit** (after ~30 days of calibration_samples accumulation):
```bash
curl -X POST http://localhost/api/admin/fit-temperature-scaler \
  -H "X-Admin-Token: $ADMIN_TOKEN" \
  -H "Content-Type: application/json"
```

**Force a model retrain from TorNet/CSV data:** requires `MODEL_TRAIN_TOKEN` to be set in the environment — when unset the endpoint is disabled and returns 503. A caller-supplied `data_path` must resolve inside the repo's `data/` or `models/` directory (or under `TORNET_ROOT`); anything else is rejected.
```bash
curl -X POST http://localhost/api/model/train \
  -H "Content-Type: application/json" \
  -d '{"train_token": "'"$MODEL_TRAIN_TOKEN"'"}'
```

**Retrain from accumulated validation data:** requires admin auth (`ADMIN_TOKEN`, same as `/api/admin/*`). Honors `CALM_RETRAIN_DISABLED=true` — returns a failure without touching the model while the freeze is in place.
```bash
curl -X POST http://localhost/api/model/retrain-from-validation \
  -H "X-Admin-Token: $ADMIN_TOKEN" \
  -H "Content-Type: application/json"
```

**Check calibration data accumulation:**
```bash
docker exec calm-tornado-prediction \
  python -c "
import sqlite3
conn = sqlite3.connect('tornado_predictions.db')
cur = conn.cursor()
cur.execute('SELECT COUNT(*), SUM(outcome IS NOT NULL), SUM(outcome=\"hit\") FROM calibration_samples')
total, labeled, hits = cur.fetchone()
print(f'Total: {total}, Labeled: {labeled}, Hits: {hits}')
conn.close()
"
```

---

## 9. Rollback

Every significant deploy records a rollback hash in the commit message. To roll back to any commit:

```bash
git checkout <hash>
docker compose up --build -d
```

Or to revert the last commit non-destructively:
```bash
git revert HEAD --no-edit
git push origin main
docker compose pull && docker compose up -d
```

---

## 10. Troubleshooting

**Container exits immediately / model fails to load:**
- Check logs: `docker logs calm-tornado-prediction`
- `VAPID_FERNET_KEY` must be set; the app will fail to start without it if web push is configured.

**`model_trained: false` in `/api/model/status`:**
- CALM scores storms from weather ingredients and measured radar rotation; no `.h5` model is needed. The TorNet radar AI contributes too; `CALM_ESTIMATE_MODE=ingredients` leaves it out. Scan scores combine STP and TorNet; `CALM_STORM_SCORE_DISABLED=true` restores the previous formula. `CALM_ESTIMATE_MODE=model` also blends in the combined network, and only when trained weights are loaded.
- After a database loss, reload tornado history with `fetch_historical_spc_tornadoes(list(range(1950, <this year> + 1)))`; scores use it.
- The `.h5` weights are gitignored, so a fresh clone does not have them: restore them from a backup.
- The `.h5` model weights are in `models/saved/`. Confirm they are present: `ls models/saved/*.h5`
- If missing, the model will run in untrained mode (random outputs). Trigger a retrain or restore from backup.

**Predictions not updating / worker not running (full stack):**
- `docker compose ps` — confirm the `worker` container is running.
- `docker logs calm-prediction-worker` — check for errors.
- Worker healthcheck touches `/tmp/worker_heartbeat` every cycle; `docker inspect` can show health state.

**Nginx 502 Bad Gateway:**
- App container may not be healthy yet. Allow 30–60 s on first start (TensorFlow model load time).
- `docker compose ps` — wait until `calm-tornado-prediction` shows `healthy`.

**Lightning overlay count ticks but no strikes visible on map:**
- Hard refresh the browser (`Ctrl+Shift+R`) to clear cached JS.
- Blitzortung WebSocket may be blocked from the server's IP. Check `/api/lightning/recent` — `source_ok: false` means the backend can't reach Blitzortung.

**Push notifications not delivered:**
- Confirm `CALM_PUSH_ENABLED=1` in `.env` and that APNs key is uploaded to EAS.
- Check token registration: `curl http://localhost/api/push/expo/health`
