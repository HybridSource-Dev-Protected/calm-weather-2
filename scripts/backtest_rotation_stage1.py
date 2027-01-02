#!/usr/bin/env python3
"""Stage-1 confirmatory backtest: rotation persistence vs unseen outbreak data.

PRE-REGISTRATION
================
The preliminary backtest (reports/azshear-first-validation-2026-07-20.md,
addendum) tuned nothing-but-observed these effects on data through
2026-07-20T23:30Z, and FROZE the rules below. This script tests those exact
rules on data observed AFTER that cutoff (dominated by the 2026-07-21 outbreak,
41 SPC reports) — data that did not exist when the rules were chosen.

FROZEN RULES (do not tune — changing any of these invalidates the test):
  * Persistence rule C: >=3 consecutive 5-min-bucket samples >= 0.008 s^-1
    (matches utils/rotation_persistence.py THRESHOLD_S / MIN_RUN, whose values
    are pinned by tests/test_rotation_persistence.py)
  * Snapshot rule A (comparator): track max AzShear >= 0.010 s^-1
  * Track linking: greedy, 40 km / 45 min gap
  * Track <-> SPC event association: 40 km, obs within [-2 h, +30 min] for
    event coverage; event "caught pre-event" needs a rule-passing track with
    an observation 0..2 h BEFORE the event time
  * Fired-cell dedup: 0.4 degree x 2 h buckets; cell hit = any member row
    within 48 km / ±2 h of an SPC event (verify_skill convention)
  * Cell "WITH persistence": any rule-C track observation within 40 km / ±2 h
    of any member prediction row
  * Landspout-flagged SPC reports excluded from the primary event set,
    reported separately.

PRE-DECLARED PASS BARS:
  * H1 (decision bar): WITH/WITHOUT-persistence hit-rate ratio >= 2.0
    AND the WITH group retains >= 50% of all hit cells
    AND Fisher exact p < 0.05.
  * H2: rule C false-positive tracks <= 70% of rule A false-positive tracks
    (>=30% reduction) at event-level pre-event recall >= rule A's.

Read-only: opens the DB with mode=ro. Writes only the report file.
Usage: docker exec calm-tornado-prediction python /app/scripts/backtest_rotation_stage1.py
"""
import math
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

DB_PATH = os.getenv('DB_PATH', '/app/tornado_predictions.db')
REPORT_DIR = os.getenv('REPORT_DIR', '/app/reports')

# ── Frozen window boundary: everything before this was visible to the
#    preliminary analysis; everything after is confirmatory. ────────────────
UNSEEN_START = datetime(2026, 7, 20, 23, 30, tzinfo=timezone.utc)

# Frozen parameters (see module docstring)
THRESHOLD_S   = 0.008
MIN_RUN       = 3
BUCKET_MIN    = 5
SNAPSHOT_THR  = 0.010
LINK_KM       = 40.0
LINK_MIN      = 45.0
EVENT_KM      = 40.0
CELL_HIT_KM   = 48.0
CELL_HIT_H    = 2.0
CELL_DEG      = 0.4
H1_RATIO_BAR  = 2.0
H1_RETAIN_BAR = 0.50
H1_P_BAR      = 0.05
H2_FP_BAR     = 0.70


def hav(lat1, lon1, lat2, lon2):
    R = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def load_events(c):
    """SPC reports with true-UTC times (SPC 12Z day; HHMM UTC, <1200 -> +1 day)."""
    events, landspouts = [], []
    for rd, rt, lat, lon, st, cty, com in c.execute(
            "SELECT report_date, report_time, lat, lon, state, county, comments "
            "FROM spc_reports WHERE report_date >= '2026-07-19'"):
        try:
            d = datetime.strptime(rd, '%Y-%m-%d').replace(tzinfo=timezone.utc)
            hh, mm = int(rt[:2]), int(rt[2:])
            dt = d.replace(hour=hh, minute=mm) + (timedelta(days=1) if hh < 12 else timedelta())
        except Exception:
            continue
        if dt <= UNSEEN_START:
            continue
        e = {'dt': dt, 'lat': lat, 'lon': lon, 'st': st, 'cty': cty}
        (landspouts if 'landspout' in (com or '').lower() else events).append(e)
    return events, landspouts


def load_obs(c):
    obs = []
    for t, lat, lon, az in c.execute(
            "SELECT observed_utc, lat, lon, azshear_02km FROM azshear_observations "
            "WHERE observed_utc >= ? ORDER BY observed_utc",
            (UNSEEN_START.isoformat(),)):
        try:
            obs.append({'dt': datetime.fromisoformat(t), 'lat': lat, 'lon': lon,
                        'az': az if az is not None else 0.0})
        except Exception:
            continue
    return obs


def build_tracks(obs):
    tracks = []
    for o in obs:
        best, best_d = None, 1e9
        for tr in tracks:
            last = tr[-1]
            gap = (o['dt'] - last['dt']).total_seconds() / 60
            if gap < 0 or gap > LINK_MIN:
                continue
            d = hav(o['lat'], o['lon'], last['lat'], last['lon'])
            if d <= LINK_KM and d < best_d:
                best, best_d = tr, d
        (best.append(o) if best else tracks.append([o]))
    return [t for t in tracks if len(t) >= 2]


def bucketed_run(track, thr):
    """Longest run of consecutive 5-min buckets at/above thr (same-scan
    duplicates collapse into one bucket, matching rotation_persistence.py)."""
    buckets = {}
    for o in track:
        k = int(o['dt'].timestamp() // (BUCKET_MIN * 60))
        buckets[k] = max(buckets.get(k, 0.0), o['az'])
    best = cur = 0
    for k in sorted(buckets):
        cur = cur + 1 if buckets[k] >= thr else 0
        best = max(best, cur)
    return best


def track_features(tr):
    return {'max_az': max(o['az'] for o in tr), 'run8': bucketed_run(tr, THRESHOLD_S)}


def tornadic(tr, events):
    for e in events:
        for o in tr:
            if hav(e['lat'], e['lon'], o['lat'], o['lon']) <= EVENT_KM:
                dmin = (e['dt'] - o['dt']).total_seconds() / 60
                if -30 <= dmin <= 120:
                    return True
    return False


def events_caught_pre(rule, tracks, feats, events):
    caught = 0
    for e in events:
        ok = False
        for tr, f in zip(tracks, feats):
            if not rule(f):
                continue
            if any(hav(e['lat'], e['lon'], o['lat'], o['lon']) <= EVENT_KM
                   and 0 <= (e['dt'] - o['dt']).total_seconds() <= 7200 for o in tr):
                ok = True
                break
        caught += ok
    return caught


def fisher_exact_p(a, b, c_, d):
    """Two-sided Fisher exact via scipy if present, else hypergeometric one-sided x2 approx."""
    try:
        from scipy.stats import fisher_exact
        return float(fisher_exact([[a, b], [c_, d]])[1])
    except Exception:
        return None


def main():
    conn = sqlite3.connect(f'file:{DB_PATH}?mode=ro', uri=True)
    c = conn.cursor()
    now = datetime.now(timezone.utc)

    events, landspouts = load_events(c)
    obs = load_obs(c)
    tracks = build_tracks(obs)
    feats = [track_features(t) for t in tracks]
    labels = [tornadic(t, events) for t in tracks]

    n_tor = sum(labels)
    lines = []
    say = lambda s='': (print(s), lines.append(s))
    say('# Stage-1 Confirmatory Backtest — rotation persistence on unseen data')
    say(f'Run: {now.isoformat()[:16]}Z · window: {UNSEEN_START.isoformat()[:16]}Z -> now (frozen 2026-07-20)')
    say(f'Ground truth: {len(events)} SPC tornado events (+{len(landspouts)} landspouts excluded) · '
        f'{len(obs)} observations · {len(tracks)} multi-obs tracks ({n_tor} tornadic)')
    say()

    # ── H2: rule C vs rule A at track level ──────────────────────────────────
    rules = {'A_snapshot': lambda f: f['max_az'] >= SNAPSHOT_THR,
             'C_persist':  lambda f: f['run8'] >= MIN_RUN}
    say('## H2 — persistence vs snapshot (track level)')
    res = {}
    for name, r in rules.items():
        tp = sum(1 for f, l in zip(feats, labels) if l and r(f))
        fp = sum(1 for f, l in zip(feats, labels) if not l and r(f))
        caught = events_caught_pre(r, tracks, feats, events)
        res[name] = (tp, fp, caught)
        prec = tp / (tp + fp) if tp + fp else 0.0
        say(f'  {name:11s} TP={tp:3d} FP={fp:4d} precision={100*prec:5.1f}% '
            f'events caught pre-event: {caught}/{len(events)}')
    fp_a, fp_c = res['A_snapshot'][1], res['C_persist'][1]
    h2_pass = (fp_a > 0 and fp_c <= H2_FP_BAR * fp_a
               and res['C_persist'][2] >= res['A_snapshot'][2])
    say(f'  H2 bar: FP_C <= {H2_FP_BAR:.0%} of FP_A at >= equal pre-event recall '
        f'-> FP ratio {fp_c}/{fp_a} = {(fp_c/fp_a if fp_a else 0):.2f} '
        f'-> **{"PASS" if h2_pass else "FAIL"}**')
    say()

    # ── H1: CALM fired-cell split (the decision bar) ─────────────────────────
    fired = []
    for t, la, lo, rl in c.execute(
            "SELECT timestamp, lat, lon, risk_level FROM predictions "
            "WHERE timestamp >= ? ", (UNSEEN_START.isoformat(),)):
        if (rl or '').lower() not in ('moderate', 'high', 'extreme'):
            continue
        try:
            pdt = datetime.fromisoformat(t)
        except Exception:
            continue
        if pdt.tzinfo is None:
            pdt = pdt.replace(tzinfo=timezone.utc)
        fired.append((pdt, la, lo))

    def is_hit(pdt, la, lo):
        return any(hav(la, lo, e['lat'], e['lon']) <= CELL_HIT_KM
                   and abs((pdt - e['dt']).total_seconds()) <= CELL_HIT_H * 3600
                   for e in events)

    flagged_tracks = [tr for tr, f in zip(tracks, feats) if f['run8'] >= MIN_RUN]

    def near_flagged(pdt, la, lo):
        for tr in flagged_tracks:
            for o in tr:
                if abs((o['dt'] - pdt).total_seconds()) <= 7200 and \
                        hav(la, lo, o['lat'], o['lon']) <= EVENT_KM:
                    return True
        return False

    cells = {}
    for pdt, la, lo in fired:
        k = (round(la / CELL_DEG), round(lo / CELL_DEG),
             pdt.strftime('%m-%d') + str(pdt.hour // 2))
        hit, fl = cells.get(k, (False, False))
        cells[k] = (hit or is_hit(pdt, la, lo), fl or near_flagged(pdt, la, lo))

    wf = [(h, f) for h, f in cells.values() if f]
    wo = [(h, f) for h, f in cells.values() if not f]
    hits_wf = sum(h for h, _ in wf)
    hits_wo = sum(h for h, _ in wo)
    rate_wf = hits_wf / len(wf) if wf else 0.0
    rate_wo = hits_wo / len(wo) if wo else 0.0
    ratio = (rate_wf / rate_wo) if rate_wo > 0 else float('inf') if rate_wf > 0 else 0.0
    retain = hits_wf / (hits_wf + hits_wo) if (hits_wf + hits_wo) else 0.0
    p = fisher_exact_p(hits_wf, len(wf) - hits_wf, hits_wo, len(wo) - hits_wo)

    say('## H1 — CALM fired-cell split by persistence (DECISION BAR)')
    say(f'  WITH persistent rotation   : {len(wf):4d} cells, {hits_wf:3d} hits, '
        f'hit rate {100*rate_wf:5.1f}%, FAR {100*(1-rate_wf):5.1f}%')
    say(f'  WITHOUT persistent rotation: {len(wo):4d} cells, {hits_wo:3d} hits, '
        f'hit rate {100*rate_wo:5.1f}%, FAR {100*(1-rate_wo):5.1f}%')
    say(f'  hit-rate ratio = {ratio:.2f} (bar >= {H1_RATIO_BAR}) · '
        f'hits retained in WITH group = {100*retain:.0f}% (bar >= {H1_RETAIN_BAR:.0%}) · '
        f'Fisher p = {p if p is not None else "scipy n/a"} (bar < {H1_P_BAR})')
    h1_pass = (ratio >= H1_RATIO_BAR and retain >= H1_RETAIN_BAR
               and (p is not None and p < H1_P_BAR))
    say(f'  H1 -> **{"PASS" if h1_pass else "FAIL"}**')
    say()

    say('## Verdict')
    if h1_pass:
        say('  H1 PASSED on unseen data -> proceed to shadow discriminator (Stage 2 features first).')
    else:
        say('  H1 FAILED -> do NOT build the discriminator on persistence alone; '
            'await Stage 2 feature evaluation.')
    say(f'  H2 {"PASSED" if h2_pass else "FAILED"} (supporting evidence, not the decision bar).')
    say()
    say('Caveats: single outbreak dominates the window (spatially correlated events); '
        'fired-cell universe limited to DB-logged predictions (prob >= 0.40); '
        'landspouts excluded from primary events; rules and bars frozen pre-run '
        '(see module docstring + git history).')

    os.makedirs(REPORT_DIR, exist_ok=True)
    out = os.path.join(REPORT_DIR, f'backtest-stage1-{now.strftime("%Y-%m-%d")}.md')
    with open(out, 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(lines) + '\n')
    print(f'\nreport written: {out}')
    return 0 if h1_pass else 1


if __name__ == '__main__':
    sys.exit(main())
