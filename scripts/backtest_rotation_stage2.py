#!/usr/bin/env python3
"""Stage-2 pre-registered backtest: Tier-A features + ProbTor benchmark.

PRE-REGISTRATION (committed before the decision run; see git history)
=====================================================================
Stage 1 (2026-07-27, scripts/backtest_rotation_stage1.py) FAILED its decision
bar: low-level rotation persistence alone does not separate hits from false
alarms on unseen data. Stage 2 tests whether the Tier-A feature set — deployed
2026-07-23, BEFORE any of its evaluation data existed — discriminates, and
benchmarks everything against NOAA ProbTor on the identical storm set.

USER DECISIONS (2026-07-27): decision run waits for >=15 SPC events inside the
Tier-A window (hard stop 2026-08-15); if ProbTor wins, CALM ADOPTS ProbTor as
an input (backtested gate/badge) rather than competing with it.

FROZEN PROTOCOL:
  * Unit: NOAA ProbSevere object (ps_object_id) where matched; observations
    with no object id are greedy-linked (40 km / 45 min) into fallback tracks.
  * Features per storm (all from azshear_observations, list frozen by the
    2026-07-23 deployment): az02_max, az02_run (5-min buckets >=0.008),
    az36_max, az36_run (same rule at 3-6 km), ratio_36_02 (az36_max/az02_max),
    mesh_max, echotop50_max, vild_max, rqi_max, n_obs, span_min.
  * Labels: SPC = tornado report (true UTC; landspouts excluded) within
    40 km / [-2 h, +30 min] of any observation of the storm (DECISION label);
    WARN = NWS tornado warning within 40 km / ±90 min (screening label).
  * Scoring: average precision (PR-AUC) per solo feature + a logistic
    combination over the frozen feature list, leave-one-UTC-day-out.
  * Benchmark: probtor_max, scored identically, compared ONLY on the
    ps-matched storm subset (apples-to-apples).
  * DECISION BARS (SPC label, ps-matched subset):
      BUILD      combo_AP >= 1.5 x base_rate AND combo_AP >= probtor_AP
      ADOPT      probtor_AP >= 1.5 x base_rate AND probtor_AP > combo_AP
      CEILING    neither clears 1.5 x base_rate -> storm-scale effort paused

Modes:
  --check   readiness only (event count vs trigger); exit 0 when triggered
  --force   run the analysis even if the trigger is not met (results are
            then explicitly labeled PRELIMINARY, not a decision)
Read-only DB access (mode=ro); writes only the report file.
"""
import argparse
import math
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

DB_PATH = os.getenv('DB_PATH', '/app/tornado_predictions.db')
REPORT_DIR = os.getenv('REPORT_DIR', '/app/reports')

TIER_A_START = datetime(2026, 7, 23, 18, 35, tzinfo=timezone.utc)
TRIGGER_MIN_EVENTS = 15
HARD_STOP = datetime(2026, 8, 15, 0, 0, tzinfo=timezone.utc)

THRESHOLD_S = 0.008
BUCKET_MIN = 5
EVENT_KM = 40.0
EVENT_PRE_S = 2 * 3600      # obs up to 2 h before event
EVENT_POST_S = 30 * 60      # obs up to 30 min after
WARN_KM = 40.0
WARN_S = 90 * 60
LINK_KM = 40.0
LINK_MIN = 45.0
BAR_MULT = 1.5

FEATURES = ['az02_max', 'az02_run', 'az36_max', 'az36_run', 'ratio_36_02',
            'mesh_max', 'echotop50_max', 'vild_max', 'rqi_max', 'n_obs', 'span_min']


def hav(lat1, lon1, lat2, lon2):
    R = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def spc_events(c):
    evs = []
    for rd, rt, lat, lon, com in c.execute(
            "SELECT report_date, report_time, lat, lon, comments FROM spc_reports "
            "WHERE report_date >= '2026-07-22'"):
        try:
            d = datetime.strptime(rd, '%Y-%m-%d').replace(tzinfo=timezone.utc)
            hh, mm = int(rt[:2]), int(rt[2:])
            dt = d.replace(hour=hh, minute=mm) + (timedelta(days=1) if hh < 12 else timedelta())
        except Exception:
            continue
        if dt < TIER_A_START or 'landspout' in (com or '').lower():
            continue
        evs.append({'dt': dt, 'lat': lat, 'lon': lon})
    return evs


def readiness(c):
    n = len(spc_events(c))
    now = datetime.now(timezone.utc)
    triggered = n >= TRIGGER_MIN_EVENTS or now >= HARD_STOP
    print(f'Stage-2 readiness: {n} SPC events in Tier-A window '
          f'(trigger >= {TRIGGER_MIN_EVENTS} or {HARD_STOP.date()}) -> '
          f'{"TRIGGERED" if triggered else "not yet"}')
    return triggered


def bucket_run(series, thr):
    buckets = {}
    for dt, v in series:
        k = int(dt.timestamp() // (BUCKET_MIN * 60))
        buckets[k] = max(buckets.get(k, 0.0), v or 0.0)
    best = cur = 0
    for k in sorted(buckets):
        cur = cur + 1 if buckets[k] >= thr else 0
        best = max(best, cur)
    return best


def build_storms(c):
    rows = c.execute(
        "SELECT observed_utc, lat, lon, azshear_02km, azshear_36km, mesh_mm, "
        "echotop50_km, vil_density, rqi, probtor, ps_object_id "
        "FROM azshear_observations WHERE observed_utc >= ? ORDER BY observed_utc",
        (TIER_A_START.isoformat(),)).fetchall()
    by_obj, orphans = defaultdict(list), []
    for r in rows:
        try:
            o = {'dt': datetime.fromisoformat(r[0]), 'lat': r[1], 'lon': r[2],
                 'az02': r[3], 'az36': r[4], 'mesh': r[5], 'et50': r[6],
                 'vild': r[7], 'rqi': r[8], 'probtor': r[9], 'oid': r[10]}
        except Exception:
            continue
        (by_obj[o['oid']].append(o) if o['oid'] else orphans.append(o))
    tracks = []
    for o in orphans:                      # greedy fallback for unmatched obs
        best, best_d = None, 1e9
        for tr in tracks:
            gap = (o['dt'] - tr[-1]['dt']).total_seconds() / 60
            if gap < 0 or gap > LINK_MIN:
                continue
            d = hav(o['lat'], o['lon'], tr[-1]['lat'], tr[-1]['lon'])
            if d <= LINK_KM and d < best_d:
                best, best_d = tr, d
        (best.append(o) if best else tracks.append([o]))
    storms = list(by_obj.values()) + tracks
    return [s for s in storms if len(s) >= 2]


def featurize(s):
    g = lambda k: [o[k] for o in s if o[k] is not None]
    az02, az36 = (g('az02') or [0.0]), (g('az36') or [0.0])
    f = {
        'az02_max': max(az02),
        'az02_run': bucket_run([(o['dt'], o['az02']) for o in s], THRESHOLD_S),
        'az36_max': max(az36),
        'az36_run': bucket_run([(o['dt'], o['az36']) for o in s], THRESHOLD_S),
        'ratio_36_02': (max(az36) / max(az02)) if max(az02) > 0 else 0.0,
        'mesh_max': max(g('mesh') or [0.0]),
        'echotop50_max': max(g('et50') or [0.0]),
        'vild_max': max(g('vild') or [0.0]),
        'rqi_max': max(g('rqi') or [0.0]),
        'n_obs': float(len(s)),
        'span_min': (s[-1]['dt'] - s[0]['dt']).total_seconds() / 60,
        'probtor_max': max(g('probtor')) if g('probtor') else None,
        'ps_matched': any(o['oid'] for o in s),
        'day': s[0]['dt'].strftime('%m-%d'),
    }
    return f


def label_spc(s, events):
    for e in events:
        for o in s:
            if hav(e['lat'], e['lon'], o['lat'], o['lon']) <= EVENT_KM:
                dsec = (e['dt'] - o['dt']).total_seconds()
                if -EVENT_POST_S <= dsec <= EVENT_PRE_S:
                    return 1
    return 0


def label_warn(s, warns):
    for wdt, wla, wlo in warns:
        for o in s:
            if abs((o['dt'] - wdt).total_seconds()) <= WARN_S and \
                    hav(wla, wlo, o['lat'], o['lon']) <= WARN_KM:
                return 1
    return 0


def average_precision(ys, scores):
    pairs = sorted(zip(scores, ys), key=lambda t: (-(t[0] if t[0] is not None else -1e9)))
    tp = 0
    ap, npos = 0.0, sum(ys)
    if npos == 0:
        return None
    for i, (_, y) in enumerate(pairs, 1):
        if y:
            tp += 1
            ap += tp / i
    return ap / npos


def logistic_lodo(storms_f, ys, feature_keys):
    """Leave-one-UTC-day-out logistic regression; returns out-of-fold scores."""
    try:
        import numpy as np
        from sklearn.linear_model import LogisticRegression
        from sklearn.preprocessing import StandardScaler
    except Exception:
        return None
    days = sorted({f['day'] for f in storms_f})
    X = np.array([[f[k] or 0.0 for k in feature_keys] for f in storms_f], dtype=float)
    y = np.array(ys)
    scores = np.zeros(len(y))
    for d in days:
        te = np.array([f['day'] == d for f in storms_f])
        tr = ~te
        if y[tr].sum() == 0 or y[tr].sum() == tr.sum():
            scores[te] = float(y[tr].mean())
            continue
        sc = StandardScaler().fit(X[tr])
        m = LogisticRegression(max_iter=1000, C=1.0).fit(sc.transform(X[tr]), y[tr])
        scores[te] = m.predict_proba(sc.transform(X[te]))[:, 1]
    return list(scores)


def main():
    ap_ = argparse.ArgumentParser()
    ap_.add_argument('--check', action='store_true')
    ap_.add_argument('--force', action='store_true')
    args = ap_.parse_args()

    conn = sqlite3.connect(f'file:{DB_PATH}?mode=ro', uri=True)
    c = conn.cursor()
    triggered = readiness(c)
    if args.check:
        return 0 if triggered else 1
    if not triggered and not args.force:
        print('Trigger not met — refusing decision run (use --force for a '
              'PRELIMINARY, non-decision look).')
        return 2
    decision_grade = triggered

    events = spc_events(c)
    warns = []
    for sent, la, lo in c.execute(
            "SELECT sent, lat, lon FROM nws_tornado_warnings WHERE sent >= ? AND lat IS NOT NULL",
            (TIER_A_START.isoformat(),)).fetchall():
        try:
            wdt = datetime.fromisoformat(sent)
            warns.append((wdt.replace(tzinfo=wdt.tzinfo or timezone.utc), la, lo))
        except Exception:
            continue

    storms = build_storms(c)
    fs = [featurize(s) for s in storms]
    y_spc = [label_spc(s, events) for s in storms]
    y_wrn = [label_warn(s, warns) for s in storms]

    lines = []
    say = lambda t='': (print(t), lines.append(t))
    now = datetime.now(timezone.utc)
    say('# Stage-2 Backtest — Tier-A features + ProbTor benchmark')
    say(f'Run {now.isoformat()[:16]}Z · grade: '
        f'{"DECISION (trigger met)" if decision_grade else "PRELIMINARY (--force, NOT a decision)"}')
    say(f'Storms: {len(storms)} ({sum(1 for f in fs if f["ps_matched"])} ps-matched) · '
        f'SPC events: {len(events)} · tornadic storms: {sum(y_spc)} · '
        f'warned storms: {sum(y_wrn)}')
    say()

    for label_name, ys in (('SPC (decision label)', y_spc), ('NWS-warning (screening)', y_wrn)):
        base = sum(ys) / len(ys) if ys else 0.0
        say(f'## Label: {label_name} — base rate {100*base:.1f}%')
        for k in FEATURES:
            ap = average_precision(ys, [f[k] for f in fs])
            say(f'  {k:14s} AP={ap:.3f}  ({ap/base:.1f}x base)' if ap is not None and base
                else f'  {k:14s} AP=n/a')
        combo = logistic_lodo(fs, ys, FEATURES)
        ap_combo = average_precision(ys, combo) if combo else None
        say(f'  {"COMBO(LODO)":14s} AP={ap_combo:.3f}  ({ap_combo/base:.1f}x base)'
            if ap_combo is not None and base else '  COMBO: n/a')
        # ProbTor on ps-matched subset, same storms for both sides
        sub = [(f, y_) for f, y_ in zip(fs, ys) if f['ps_matched'] and f['probtor_max'] is not None]
        if sub:
            sy = [y_ for _, y_ in sub]
            sbase = sum(sy) / len(sy)
            ap_pt = average_precision(sy, [f['probtor_max'] for f, _ in sub])
            sub_scores = None
            if combo:
                idx = {id(f): sc for f, sc in zip(fs, combo)}
                sub_scores = [idx[id(f)] for f, _ in sub]
            ap_cb = average_precision(sy, sub_scores) if sub_scores else None
            say(f'  ps-matched subset n={len(sub)} base={100*sbase:.1f}%: '
                f'ProbTor AP={ap_pt if ap_pt is not None else float("nan"):.3f} vs '
                f'COMBO AP={ap_cb if ap_cb is not None else float("nan"):.3f}')
            if label_name.startswith('SPC') and decision_grade and sbase > 0:
                bar = BAR_MULT * sbase
                if ap_cb is not None and ap_cb >= bar and (ap_pt is None or ap_cb >= ap_pt):
                    verdict = 'BUILD — combo clears the bar and matches/beats ProbTor'
                elif ap_pt is not None and ap_pt >= bar:
                    verdict = 'ADOPT PROBTOR — it discriminates; ingest it (backtested gate) per 2026-07-27 decision'
                else:
                    verdict = 'CEILING — neither clears 1.5x base rate; pause storm-scale effort'
                say(f'  ## DECISION: {verdict}')
        say()

    say('Caveats: features frozen by 2026-07-23 deployment; protocol+bars frozen '
        'pre-run (git history); ProbTor comparison restricted to ps-matched storms; '
        'AP on small positive counts is noisy — decision grade requires the event trigger.')
    os.makedirs(REPORT_DIR, exist_ok=True)
    out = os.path.join(REPORT_DIR, f'backtest-stage2-{now.strftime("%Y-%m-%d")}'
                                   f'{"" if decision_grade else "-PRELIM"}.md')
    with open(out, 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(lines) + '\n')
    print(f'\nreport written: {out}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
