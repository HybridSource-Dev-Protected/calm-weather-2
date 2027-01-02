#!/usr/bin/env python3
"""Stage-3 pre-registered gate trial: can ProbTor / mid-level rotation cut FAR?

PRE-REGISTRATION (committed before the forward evaluation; see git history)
==========================================================================
Stage 1 (2026-07-27) killed rotation persistence as a predictor. Stage 2
(2026-07-30, replicated 2026-07-31) found the first real discriminators on the
SPC label: NOAA ProbTor (AP 0.234-0.276, ~19-25x base rate) and — matching it
in both runs — az36_max, our own 3-6 km mid-level azimuthal shear (AP
0.219-0.274). The 11-feature combination failed twice and is abandoned.

This stage tests the only thing that actually moves false alarms: a GATE that
suppresses CALM's weakest firings. It does NOT add hits — it can only remove
alerts — so the whole question is whether it removes far more false alarms
than hits.

ARMS (thresholds frozen here, chosen on the calibration window at comparable
aggressiveness so the comparison is fair — ~33% vs ~36% of firings suppressed):
  A  probtor   suppress a moderate+ firing when ProbTor  <  2   (percent)
  B  az36      suppress a moderate+ firing when az36_max <  0.008 s^-1
  C  hybrid    use ProbTor when available, else az36 (ProbTor covers ~68% of
               firings at +/-20 min, az36 ~80%; the hybrid exists so an
               outage of NOAA's feed cannot blind the gate)

FAIL-OPEN, ALWAYS: a firing with no evidence within MATCH_KM / MATCH_MIN is
never suppressed. A gate may only act on evidence it actually has.

PRIMARY PASS BAR (pre-declared, forward window only):
    FAR_after <= FAR_before - 0.05   AND   hit_retention >= 0.90
A gate that clears this cuts false alarms materially while losing at most one
hit in ten. Anything less is not worth the missed-tornado risk.

WINDOWS:
  calibration : Tier-A start .. FORWARD_START  (in-sample; thresholds were
                chosen here, so results are labelled CALIBRATION and are NEVER
                a decision)
  forward     : FORWARD_START .. now           (unseen at pre-registration;
                the only window that can decide anything)

No live code is involved: the gate is evaluated offline by joining fired
predictions to the observations the scan already logs, so nothing can break in
production while this runs. Read-only (mode=ro).

Usage:
  --check        report forward-window readiness only
  --calibrate    run on the calibration window (exploratory, not a decision)
  (default)      run the forward decision evaluation
"""
import argparse
import math
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

DB_PATH = os.getenv('DB_PATH', '/app/tornado_predictions.db')
REPORT_DIR = os.getenv('REPORT_DIR', '/app/reports')

TIER_A_START = datetime(2026, 7, 23, 18, 35, tzinfo=timezone.utc)
FORWARD_START = datetime(2026, 8, 1, 0, 0, tzinfo=timezone.utc)
TRIGGER_MIN_EVENTS = 15
HARD_STOP = datetime(2026, 9, 15, 0, 0, tzinfo=timezone.utc)

# Frozen gate thresholds
PROBTOR_MIN = 2.0        # percent, as published by ProbSevere
AZ36_MIN = 0.008         # s^-1
MATCH_KM = 40.0          # evidence must be this close to the firing
MATCH_MIN = 20.0         # ...and this recent (a live gate sees recent scans)

# Hit matching (verify_skill / Stage-1 convention)
CELL_DEG = 0.4
CELL_HIT_KM = 48.0
CELL_HIT_H = 2.0

# Pass bar
BAR_FAR_DROP = 0.05
BAR_HIT_RETENTION = 0.90


def hav(lat1, lon1, lat2, lon2):
    R = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def load_events(c, start):
    """SPC tornado reports (true UTC; landspouts excluded) at/after start."""
    out = []
    for rd, rt, lat, lon, com in c.execute(
            "SELECT report_date, report_time, lat, lon, comments FROM spc_reports "
            "WHERE report_date >= '2026-07-22'"):
        try:
            d = datetime.strptime(rd, '%Y-%m-%d').replace(tzinfo=timezone.utc)
            hh, mm = int(rt[:2]), int(rt[2:])
            dt = d.replace(hour=hh, minute=mm) + (timedelta(days=1) if hh < 12 else timedelta())
        except Exception:
            continue
        if dt < start or 'landspout' in (com or '').lower():
            continue
        out.append({'dt': dt, 'lat': lat, 'lon': lon})
    return out


def load_fired(c, start, end):
    out = []
    for t, la, lo, rl in c.execute(
            "SELECT timestamp, lat, lon, risk_level FROM predictions WHERE timestamp >= ?",
            (start.isoformat(),)):
        if (rl or '').lower() not in ('moderate', 'high', 'extreme'):
            continue
        if la is None or lo is None:
            continue
        try:
            dt = datetime.fromisoformat(t)
        except Exception:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if dt < start or (end and dt > end):
            continue
        out.append({'dt': dt, 'lat': la, 'lon': lo})
    return out


def load_obs(c, start):
    out = []
    for t, la, lo, pt, az in c.execute(
            "SELECT observed_utc, lat, lon, probtor, azshear_36km FROM azshear_observations "
            "WHERE observed_utc >= ?", (start.isoformat(),)):
        try:
            dt = datetime.fromisoformat(t)
        except Exception:
            continue
        out.append({'dt': dt, 'lat': la, 'lon': lo, 'probtor': pt, 'az36': az})
    return out


def evidence_for(f, obs):
    """Best (max) ProbTor and az36 within MATCH_KM / MATCH_MIN of a firing."""
    pt, az = None, None
    for o in obs:
        if abs((o['dt'] - f['dt']).total_seconds()) > MATCH_MIN * 60:
            continue
        if hav(f['lat'], f['lon'], o['lat'], o['lon']) > MATCH_KM:
            continue
        if o['probtor'] is not None:
            pt = o['probtor'] if pt is None else max(pt, o['probtor'])
        if o['az36'] is not None:
            az = o['az36'] if az is None else max(az, o['az36'])
    return pt, az


def arm_suppresses(arm, pt, az):
    """True = this arm would suppress the firing. Fail-open on missing data."""
    if arm == 'probtor':
        return pt is not None and pt < PROBTOR_MIN
    if arm == 'az36':
        return az is not None and az < AZ36_MIN
    if arm == 'hybrid':
        if pt is not None:
            return pt < PROBTOR_MIN
        if az is not None:
            return az < AZ36_MIN
        return False
    raise ValueError(arm)


def score(cells):
    """cells: list of (is_hit,) -> (n, hits, FAR)."""
    n = len(cells)
    hits = sum(1 for h in cells if h)
    return n, hits, (1 - hits / n) if n else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--calibrate', action='store_true')
    args = ap.parse_args()

    conn = sqlite3.connect(f'file:{DB_PATH}?mode=ro', uri=True)
    c = conn.cursor()
    now = datetime.now(timezone.utc)

    start = TIER_A_START if args.calibrate else FORWARD_START
    end = FORWARD_START if args.calibrate else None
    events_all = load_events(c, start)
    events = [e for e in events_all if (end is None or e['dt'] <= end)]

    triggered = len(events) >= TRIGGER_MIN_EVENTS or now >= HARD_STOP
    if args.check:
        print('Stage-3 forward readiness: %d SPC events since %s '
              '(trigger >= %d or %s) -> %s'
              % (len(events), FORWARD_START.date(), TRIGGER_MIN_EVENTS,
                 HARD_STOP.date(), 'TRIGGERED' if triggered else 'not yet'))
        return 0 if triggered else 1
    if not args.calibrate and not triggered:
        print('Stage-3: forward window has %d/%d SPC events — refusing to decide yet.'
              % (len(events), TRIGGER_MIN_EVENTS))
        return 2

    fired = load_fired(c, start, end)
    obs = load_obs(c, start)

    def is_hit(f):
        return any(hav(f['lat'], f['lon'], e['lat'], e['lon']) <= CELL_HIT_KM
                   and abs((f['dt'] - e['dt']).total_seconds()) <= CELL_HIT_H * 3600
                   for e in events)

    # Attach evidence + outcome, then dedup to storm-cells (0.4 deg / 2 h).
    cells = {}
    cov_pt = cov_az = 0
    for f in fired:
        pt, az = evidence_for(f, obs)
        cov_pt += pt is not None
        cov_az += az is not None
        k = (round(f['lat'] / CELL_DEG), round(f['lon'] / CELL_DEG),
             f['dt'].strftime('%m-%d') + str(f['dt'].hour // 2))
        cur = cells.get(k)
        hit = is_hit(f)
        if cur is None:
            cells[k] = {'hit': hit, 'pt': pt, 'az': az}
        else:
            cur['hit'] = cur['hit'] or hit
            if pt is not None:
                cur['pt'] = pt if cur['pt'] is None else max(cur['pt'], pt)
            if az is not None:
                cur['az'] = az if cur['az'] is None else max(cur['az'], az)

    lines = []
    say = lambda s='': (print(s), lines.append(s))
    grade = 'CALIBRATION (in-sample — NOT a decision)' if args.calibrate else 'FORWARD DECISION'
    say('# Stage-3 Gate Trial — ProbTor / mid-level rotation')
    say('Run %sZ · grade: %s' % (now.isoformat()[:16], grade))
    say('Window %s -> %s · %d SPC events · %d firings -> %d deduped cells'
        % (start.date(), (end or now).date(), len(events), len(fired), len(cells)))
    say('Evidence coverage of firings (%.0f km / %.0f min): ProbTor %.0f%% · az36 %.0f%%'
        % (MATCH_KM, MATCH_MIN, 100 * cov_pt / max(1, len(fired)),
           100 * cov_az / max(1, len(fired))))
    say('Frozen: ProbTor<%.0f · az36<%.3f · fail-open · bar FAR-%.2f & retention>=%.0f%%'
        % (PROBTOR_MIN, AZ36_MIN, BAR_FAR_DROP, 100 * BAR_HIT_RETENTION))
    say()

    base_cells = [v['hit'] for v in cells.values()]
    n0, h0, far0 = score(base_cells)
    say('## Baseline (no gate)')
    say('  cells=%d hits=%d FAR=%.3f' % (n0, h0, far0))
    say()

    say('## Arms')
    results = {}
    for arm in ('probtor', 'az36', 'hybrid'):
        kept = [v['hit'] for v in cells.values()
                if not arm_suppresses(arm, v['pt'], v['az'])]
        n1, h1, far1 = score(kept)
        supp = n0 - n1
        ret = (h1 / h0) if h0 else 1.0
        passed = (far1 <= far0 - BAR_FAR_DROP) and (ret >= BAR_HIT_RETENTION)
        results[arm] = (far1, ret, passed)
        say('  %-8s suppressed %3d/%3d cells (%.0f%%) | kept hits %d/%d (retention %.0f%%) | '
            'FAR %.3f -> %.3f (%+.3f) | %s'
            % (arm, supp, n0, 100 * supp / max(1, n0), h1, h0, 100 * ret,
               far0, far1, far1 - far0, 'PASS' if passed else 'fail'))
    say()

    if args.calibrate:
        say('## Verdict: none — calibration window, thresholds were chosen here.')
        say('   The forward run after %s is the only thing that can decide.' % FORWARD_START.date())
    else:
        winners = [a for a, (_, _, p) in results.items() if p]
        if winners:
            best = min(winners, key=lambda a: results[a][0])
            say('## DECISION: PROMOTE "%s" to shadow->live gate (passed the pre-declared bar; '
                'FAR %.3f, retention %.0f%%)' % (best, results[best][0], 100 * results[best][1]))
        else:
            say('## DECISION: NO GATE — no arm cleared FAR-%.2f with >=%.0f%% hit retention. '
                'Do not wire a gate; ProbTor stays a display/benchmark signal only.'
                % (BAR_FAR_DROP, 100 * BAR_HIT_RETENTION))
    say()
    say('Caveats: gate can only remove alerts, never add hits; hit counts are small so '
        'retention is coarse; thresholds frozen pre-run (git history); evaluation joins '
        'logged observations offline — no live code path was involved.')

    os.makedirs(REPORT_DIR, exist_ok=True)
    tag = 'calib' if args.calibrate else 'forward'
    out = os.path.join(REPORT_DIR, 'backtest-stage3-%s-%s.md' % (tag, now.strftime('%Y-%m-%d')))
    with open(out, 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(lines) + '\n')
    print('\nreport written: %s' % out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
