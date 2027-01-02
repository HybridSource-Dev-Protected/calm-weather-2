# Surviving a reboot

CALM runs on Docker Desktop on the NUCBOX. Docker Desktop is a **desktop
application, not a Windows service** — it starts when a user signs in and at no
other time. That single fact is why a reboot takes CALM off the air.

## What actually happened on 2026-09-14

| Time | Event |
|---|---|
| 23:31 | Windows rebooted (security update) |
| 23:31 – 07:02 | No signed-in session → no Docker Desktop → no engine → **no containers** |
| ~07:02 | Mark signed in; Docker Desktop auto-started; the stack came back |

**7.9 hours down.** Nothing was misconfigured in compose: all four services carry
`restart: unless-stopped`, which is correct and would have restarted them
instantly. A restart policy is enforced *by the Docker daemon*, so it is worth
exactly nothing while the daemon itself is not running.

## The three layers

Each layer covers a failure the one below it cannot.

### 1. `restart: unless-stopped` (already in `docker-compose.yml`)

Covers a container that crashes or exits while the engine is up. Keep
`unless-stopped` rather than `always`: a container you stop by hand for
maintenance should *stay* stopped, which is the same declared-not-inferred
discipline `utils/maintenance.py` applies to scoring.

### 2. The watchdog task (this change)

`scripts/calm_watchdog.ps1`, run by the scheduled task **CALM Stack Watchdog**
at logon (+30 s) and every 5 minutes after:

1. Stands down entirely if `.calm-maintenance` exists in the repo root.
2. Starts `Docker Desktop.exe` if the process is not running.
3. Waits up to 5 minutes for the engine to answer `docker info`.
4. Compares `compose config --services` against `compose ps --status=running`
   and runs `docker compose up -d` **only if something is missing**. A healthy
   stack is never touched.

Covers: Docker Desktop not configured to auto-start, Docker Desktop killed or
crashed, a container that failed to come back, a stack left down after a manual
`compose down`.

It runs as Mark with an interactive token — required, because a task in
session 0 can reach the docker CLI but cannot start the Docker Desktop GUI.
It is launched via `scripts/calm_watchdog.vbs` purely so a console window does
not flash every 5 minutes.

### 3. Reaching a signed-in session — **the layer that needs a human decision**

Layers 1 and 2 both need a logged-in session to exist. Windows offers two ways
to get there without someone at the keyboard, and they cover different failures:

| | Covers | Cost |
|---|---|---|
| **ARSO** — *Settings → Accounts → Sign-in options → "Use my sign-in info to automatically finish setting up my device after an update and restart"* | Update-initiated reboots — **the 2026-09-14 case** | None. No stored password; Windows re-locks the screen after signing in. |
| **Full auto-logon** | *Every* reboot: power loss, crash, manual restart | The account password is stored on the box. Sysinternals `Autologon.exe` keeps it as an LSA secret rather than plaintext in the registry, which is the lesser evil, but anyone with physical access boots straight into a live session. |

ARSO is the default recommendation: it closes the failure that has actually bitten
twice, at no security cost. Full auto-logon is a judgement call about physical
access to the NUCBOX — it is not configured here.

Neither survives the box being off. A UPS is the answer to that, not software.

## Operating it

```powershell
# Install or re-install (no elevation needed)
powershell -ExecutionPolicy Bypass -File scripts\install_watchdog.ps1

# Remove
powershell -ExecutionPolicy Bypass -File scripts\install_watchdog.ps1 -Uninstall

# Run once by hand, with output on the console
powershell -ExecutionPolicy Bypass -File scripts\calm_watchdog.ps1
```

```powershell
# Did it run? Did it succeed? LastTaskResult 0 is success.
Get-ScheduledTask -TaskName 'CALM Stack Watchdog' | Get-ScheduledTaskInfo
```

The log is `logs/watchdog.log` (gitignored, rotated once past 5 MB). A quiet log
is a healthy one — expect a `Stack healthy` line every 5 minutes.

### Planned downtime

```bash
touch .calm-maintenance        # watchdog stands down
docker compose down
# ... work ...
docker compose up -d
rm .calm-maintenance           # watchdog resumes
```

Then record the window so the outage does not count against skill metrics —
`scripts/mark_maintenance.py`, per [DISASTER-RECOVERY.md](DISASTER-RECOVERY.md)
and `utils/maintenance.py`. The sentinel file and the scoring window are
separate things: the sentinel stops the watchdog fighting you, the maintenance
window stops the missed storms being scored as false negatives.

## Known limits

- **A wedged engine is reported, not fixed.** If Docker Desktop is running but
  `docker info` never answers, the watchdog logs an ERROR and exits 1 rather than
  killing the process. Deliberately conservative — force-restarting a busy engine
  mid-scan is worse than an alert.
- **Container health is not checked, only whether it is running.** A container
  that is up but wedged looks healthy to the watchdog. Compose healthchecks plus
  `restart: unless-stopped` are what cover that.
- **Nothing here monitors from outside the box.** If the NUCBOX loses power or
  network, no local watchdog can tell you. External uptime monitoring is a
  separate, still-open gap.
