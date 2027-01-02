# CALM Disaster Recovery

Rebuilding a working CALM on new hardware. Written for the case where the current
box is gone and you are starting from a clone plus a backup archive.

## What lives where

Git carries the code and nothing else. Three things are gitignored on purpose and
exist only on the running machine:

| Asset | Size | If lost |
|---|---|---|
| `tornado_predictions.db` | ~71 MB | **Unrecoverable.** 17 tables: `predictions`, `labeled_events`, `couplet_observations`, `azshear_observations`, `nws_lead_backup_240`, `validation_results`, and the rest. Every skill figure CALM reports (`scripts/verify_skill.py`) is derived from this. Historical predictions cannot be re-derived — the radar volumes they were computed from are gone. |
| `models/saved/` | ~375 MB | Retrainable in principle, but these are the specific weights the current verified POD/FAR numbers describe. A retrained model is a *different* model with different behaviour. |
| `.env` | <1 KB | App will not boot. Contains API keys and the VAPID keypair — regenerating VAPID keys **invalidates every existing web-push subscription**. |

Not backed up, deliberately: `data/` (~96 GB, 104k files). It is HRRR/NEXRAD download
cache and refills itself. Backing it up would turn a 450 MB job into a 96 GB one for
zero recovery value.

## Taking a backup

```bash
export CALM_BACKUP_PASSPHRASE='...'          # PowerShell: $env:CALM_BACKUP_PASSPHRASE='...'
python scripts/backup_calm.py
```

Produces `backups/calm-<UTCstamp>.tar.gz.enc` (~368 MB, ~30 s) plus a plaintext
manifest recording sizes, SHA-256, and the git commit the data belongs to.

The database is snapshotted through sqlite3's online backup API and integrity-checked
before packing — safe to run while the scanner is writing. Do **not** substitute a
plain file copy: the DB is in WAL mode and a naive copy can restore corrupt.

Two things that are easy to get wrong:

- **The passphrase must not live only on this machine.** A passphrase that dies with
  the box protects nothing. Password manager, or written down somewhere off-site.
- **The archive must not live only on this machine either.** Pass `--upload` to push
  it somewhere: `--upload 'rclone copy {archive} b2:calm-backups/'`. Until you do,
  the backup shares a fate with the thing it is protecting.

### Scheduling it

On Linux, `scripts/backup_daily.sh` wraps the script for cron: it reads the passphrase
from `~/.config/calm/backup.env` (mode 0600), writes to `~/calm-backups`, and prunes
archives older than 14 days only after a successful run.

```
30 3 * * * /path/to/calmweatherio/scripts/backup_daily.sh >> ~/calm-backups/backup.log 2>&1
```

To also copy each archive to a NAS, create `~/.config/calm/nas.env` with `CALM_NAS_HOST`,
`CALM_NAS_SHARE` and `CALM_NAS_DIR` (options are documented in `scripts/nas_copy.sh`). Each
copy is read back and checksummed; NAS copies are pruned after 30 days.

Any scheduler works — the script is a single command with no daemon. On Windows,
Task Scheduler running daily; on Linux, a cron entry. Keep at least a week of
archives so a corruption you didn't notice yesterday is still recoverable.

## Restoring onto a new box

**1. Clone the code.**

```bash
git clone https://github.com/darkmatter91/calmweatherio.git
cd calmweatherio
```

Check out the commit the archive was built from — the manifest's `git_head` field
tells you which one. Restoring a database into materially older or newer code risks
schema mismatch; `app.py` applies additive `ALTER TABLE` migrations on boot, so
newer code over an older DB is normally fine, but the reverse is not.

**2. Unpack the archive.** This never writes over a live instance — it stages into a
separate directory:

```bash
export CALM_BACKUP_PASSPHRASE='...'
python scripts/backup_calm.py --restore /path/to/calm-<stamp>.tar.gz.enc
```

It verifies the SHA-256 against the manifest first and refuses to continue on a
mismatch. A checksum failure means the archive is truncated or corrupt — go to an
older one rather than trying to use it.

**3. Put the pieces in place.** Stop the stack first if anything is running:

```bash
cp <restored>/tornado_predictions.db  ./tornado_predictions.db
cp <restored>/env                     ./.env
mkdir -p models/saved && cp -r <restored>/models_saved/* models/saved/
```

**4. Bring it up.**

```bash
docker compose up -d
```

See `DOCKER.md` for stack specifics. `data/` will be empty; the scanner refills it
on the next cycles, so expect the first few scans to be slower than steady state.

**5. Verify before trusting it.**

```bash
python scripts/verify_skill.py          # read-only; should match pre-migration numbers
```

Then confirm in the app: predictions appear on the map, `/stats` renders, and the
model version on `/model` is the one you expect. If `verify_skill.py` reports numbers
that differ materially from what you had, stop — something restored wrong.

## Notes

- **Keep `CALM_RETRAIN_DISABLED=true`** through a migration. A restored instance
  auto-retraining before you have verified it is how you lose the good weights you
  just restored.
- Web push subscriptions in `push_subscriptions` are tied to the VAPID keypair in
  `.env`. Restore the same `.env` and they keep working; generate a new keypair and
  every subscriber silently stops receiving alerts.
- The backup captures a consistent point in time. Tables under retention pruning
  (e.g. `calibration_samples`, see `app.py`) will legitimately differ from a later
  read of the live DB. That is expected and is not a sign of a bad backup.
