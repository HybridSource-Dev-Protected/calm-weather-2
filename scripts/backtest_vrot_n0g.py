#!/usr/bin/env python3
"""Event-anchored N0G rotation backtest (2026-08-17).

Replays the DEPLOYED compute_vrot (N0G super-res base velocity + local-median
flow removal, commit f9bb9df) against archived Level 3 data in
unidata-nexrad-level3 (verified >= 180 days of retention) to retest, with
clean measurement, the June rotation-gate verdict that was reached on
16-level quantized N0S data.

Two tests, reported separately:

  Test 1 — decision-anchored gate retest (symmetric, fair):
      CALM's own validated-hit predictions vs validated-false-alarm
      predictions (ml-/grid- rows only), each swept [-10, +50] min around the
      PREDICTION timestamp at the prediction location. Answers: "had we
      measured N0G rotation at/after flag time, would it separate hits from
      false alarms?"

  Test 2 — ground-truth-anchored capability read:
      SPC-confirmed tornado reports swept [-45, +30] min around report time
      at the report location. Answers: "does N0G Vrot see real tornadoes at
      all?" (detection-rate ceiling for the measurement itself).

Timezone note: spc_reports.report_time convention is disputed in this repo
(main parses it as UTC; the unmerged fix/spc-state-timezones branch says
per-state local). The pilot runs known hits under BOTH utc and cst
anchorings and the full run uses whichever detects more rotation — an
empirical resolution, recorded in the output.

READ-ONLY against the predictions DB; fetches S3 anonymously; bypasses the
module fetch cache entirely (it is keyed by (sites, product) with no
timestamp, so a multi-timestamp sweep would poison it / return wrong scans).

Usage:
    python scripts/backtest_vrot_n0g.py --pilot          # anchoring pilot (fast)
    python scripts/backtest_vrot_n0g.py --full [--spc-anchor utc|cst]
    Options: --db PATH (default tornado_predictions.db), --workers N (4),
             --hits N (80) --fas N (100) --spc N (100)
"""
import argparse
import json
import math
import os
import random
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging
logging.basicConfig(level=logging.WARNING)

import sqlite3
import boto3
import botocore
from botocore.config import Config as BotoConfig

import utils.nexrad_fetcher as nf

BUCKET = 'unidata-nexrad-level3'
MAX_SITE_KM = 160.0          # beyond this quality would be 'far' — unmeasurable
GRANULE_TOL_S = 480          # sample counts only if a granule exists within 8 min
VROT_PRODUCTS = ('N0G', 'N0S')  # archive replay: same preference as production

_tls = threading.local()


def _s3():
    if not hasattr(_tls, 'c'):
        _tls.c = boto3.client(
            's3', region_name='us-east-1',
            config=BotoConfig(signature_version=botocore.UNSIGNED,
                              connect_timeout=5, read_timeout=20,
                              retries={'max_attempts': 2}))
    return _tls.c


def fetch_historic(site_ids, product, now):
    """Cache-free, thread-safe stand-in for fetch_nexrad_l3_bytes.

    Picks the archived granule CLOSEST to `now` (list keys for the target and
    preceding hour) instead of "newest available", and returns (None, None)
    when nothing lands within GRANULE_TOL_S — a missing scan must read as
    'no data', never as a neighbouring scan.
    """
    if product not in VROT_PRODUCTS:
        return None, None
    for site_id in site_ids:
        site3 = site_id[1:] if len(site_id) == 4 and site_id.startswith('K') else site_id[:3]
        objs = []
        for dh in (0, 1):
            t = now - timedelta(hours=dh)
            prefix = f'{site3}_{product}_{t.year}_{t.month:02d}_{t.day:02d}_{t.hour:02d}_'
            try:
                r = _s3().list_objects_v2(Bucket=BUCKET, Prefix=prefix, MaxKeys=100)
                objs.extend(r.get('Contents') or [])
            except Exception:
                pass
        best_key, best_d = None, None
        for o in objs:
            parts = o['Key'].split('_')
            try:
                kdt = datetime(int(parts[2]), int(parts[3]), int(parts[4]),
                               int(parts[5]), int(parts[6]), int(parts[7]),
                               tzinfo=timezone.utc)
            except (ValueError, IndexError):
                continue
            d = abs((kdt - now).total_seconds())
            if best_d is None or d < best_d:
                best_key, best_d = o['Key'], d
        if best_key is not None and best_d <= GRANULE_TOL_S:
            try:
                body = _s3().get_object(Bucket=BUCKET, Key=best_key)['Body'].read()
                return body, site_id
            except Exception:
                continue
    return None, None


# Route every compute_vrot fetch in THIS process through the historic fetcher.
nf.fetch_nexrad_l3_bytes = fetch_historic


def measure_event(ev, offsets):
    """Sweep compute_vrot across `offsets` (minutes) around the event anchor."""
    info = nf.get_nearest_nexrad_site_info(ev['lat'], ev['lon'], n=3)
    if not info or info[0].get('distance_km', 9e9) > MAX_SITE_KM:
        return {**ev, 'anchor_dt': ev['anchor_dt'].isoformat(),
                'status': 'unmeasurable_range', 'samples': []}
    sites = [s['id'] for s in info]
    samples = []
    for off in offsets:
        t = ev['anchor_dt'] + timedelta(minutes=off)
        try:
            r = nf.compute_vrot(sites, ev['lat'], ev['lon'], t)
        except Exception:
            r = None
        samples.append({
            'off_min': off,
            'vrot_kt': r['vrot_kt'] if r else None,
            'quality': r['quality'] if r else None,
            'product': r['product'] if r else None,
            'flow_ms': r.get('flow_removed_ms') if r else None,
        })
    out = dict(ev)
    out['anchor_dt'] = ev['anchor_dt'].isoformat()
    out.update(status='ok', samples=samples)
    return out


def features(evt, exclude_far=True):
    vals = [s['vrot_kt'] for s in evt.get('samples', [])
            if s['vrot_kt'] is not None and not (exclude_far and s['quality'] == 'far')]
    seq = [(s['vrot_kt'] if (s['vrot_kt'] is not None and not (exclude_far and s['quality'] == 'far')) else None)
           for s in evt.get('samples', [])]
    max_v = max(vals) if vals else 0.0

    def persist(th):
        best = run = 0
        for v in seq:
            run = run + 1 if (v is not None and v >= th) else 0
            best = max(best, run)
        return best

    return {'max_vrot': max_v, 'n_det': len(vals),
            'persist40': persist(40.0), 'persist50': persist(50.0)}


def auc(pos, neg):
    """Rank-based AUC of max_vrot: P(random hit > random FA)."""
    if not pos or not neg:
        return None
    wins = ties = 0
    for p in pos:
        for n in neg:
            if p > n:
                wins += 1
            elif p == n:
                ties += 1
    return (wins + 0.5 * ties) / (len(pos) * len(neg))


def dedup(rows, key_fn, limit):
    seen, out = set(), []
    for r in rows:
        k = key_fn(r)
        if k in seen:
            continue
        seen.add(k)
        out.append(r)
        if len(out) >= limit:
            break
    return out


def spc_dt(report_date, report_time, mode):
    hhmm = str(report_time or '0').zfill(4)
    base = datetime.fromisoformat(report_date).replace(
        hour=int(hhmm[:2]) % 24, minute=int(hhmm[2:]) % 60, tzinfo=timezone.utc)
    if mode == 'cst':
        base += timedelta(hours=6)   # CST clock reading -> UTC
    return base


def load_cohorts(db_path, n_hits, n_fas, n_spc, spc_anchor):
    conn = sqlite3.connect(f'file:{os.path.abspath(db_path)}?mode=ro', uri=True)
    conn.row_factory = sqlite3.Row

    def pred_rows(outcome, tiers):
        q = conn.execute(
            "SELECT timestamp, lat, lon, location, risk_level FROM predictions "
            "WHERE validation_outcome = ? AND id NOT LIKE 'urn:%' "
            f"AND risk_level IN ({','.join('?' * len(tiers))}) "
            "AND timestamp >= datetime('now', '-90 days') "
            "AND lat IS NOT NULL ORDER BY timestamp DESC",
            (outcome, *tiers)).fetchall()
        return [
            {'cohort': outcome, 'lat': r['lat'], 'lon': r['lon'],
             'label': f"{r['location'] or '?'} ({r['risk_level']})",
             'anchor_dt': datetime.fromisoformat(r['timestamp']).astimezone(timezone.utc)
             if datetime.fromisoformat(r['timestamp']).tzinfo
             else datetime.fromisoformat(r['timestamp']).replace(tzinfo=timezone.utc)}
            for r in q
        ]

    def bucket(e):
        return (round(e['lat'] * 2) / 2, round(e['lon'] * 2) / 2,
                e['anchor_dt'].strftime('%Y-%m-%d'), e['anchor_dt'].hour // 3)

    # ALL tiers for hits (lows that verified are exactly the interesting rows);
    # moderate+ for FAs = the rows a rotation gate would actually judge.
    hits = dedup(pred_rows('hit', ('low', 'moderate', 'high', 'extreme')), bucket, n_hits)
    fas = dedup(pred_rows('false_alarm', ('moderate', 'high', 'extreme')), bucket, n_fas)

    spc = conn.execute(
        "SELECT report_date, report_time, lat, lon, state, county, ef_rating "
        "FROM spc_reports WHERE report_date >= date('now', '-90 days') "
        "AND lat BETWEEN 20 AND 55 AND lon BETWEEN -130 AND -55 "
        "ORDER BY report_date DESC, report_time DESC").fetchall()
    spc_events = [
        {'cohort': 'spc', 'lat': r['lat'], 'lon': r['lon'],
         'label': f"{r['county']}, {r['state']} ({r['ef_rating'] or 'EF?'})",
         'anchor_dt': spc_dt(r['report_date'], r['report_time'], spc_anchor)}
        for r in spc
    ]
    spc_events = dedup(spc_events, bucket, n_spc)
    conn.close()
    return hits, fas, spc_events


def run_events(events, offsets, workers, tag):
    done, out = 0, []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(measure_event, e, offsets): e for e in events}
        for f in as_completed(futs):
            out.append(f.result())
            done += 1
            if done % 10 == 0 or done == len(events):
                print(f"  [{tag}] {done}/{len(events)}", flush=True)
    return out


def summarize(name, pos_events, neg_events):
    pos = [features(e) for e in pos_events if e['status'] == 'ok']
    neg = [features(e) for e in neg_events if e['status'] == 'ok'] if neg_events else []
    lines = [f"\n### {name}"]
    lines.append(f"- measurable: pos={len(pos)}/{len(pos_events)}"
                 + (f", neg={len(neg)}/{len(neg_events)}" if neg_events else ""))
    det_p = sum(1 for f in pos if f['n_det'] > 0)
    lines.append(f"- any-couplet detection rate: pos {det_p}/{len(pos)}"
                 f" ({100 * det_p / max(1, len(pos)):.0f}%)"
                 + (f" vs neg {sum(1 for f in neg if f['n_det'] > 0)}/{len(neg)}"
                    f" ({100 * sum(1 for f in neg if f['n_det'] > 0) / max(1, len(neg)):.0f}%)" if neg else ""))
    if neg:
        a = auc([f['max_vrot'] for f in pos], [f['max_vrot'] for f in neg])
        lines.append(f"- AUC(max Vrot, hit>FA): {a:.3f}" if a is not None else "- AUC: n/a")
        lines.append("- threshold table (share of events with max Vrot >= T | with T sustained 2+ scans):")
        for th in (40, 45, 50, 55, 60):
            ph = sum(1 for f in pos if f['max_vrot'] >= th) / max(1, len(pos))
            pf = sum(1 for f in neg if f['max_vrot'] >= th) / max(1, len(neg))
            ph2 = sum(1 for f in pos if f['persist40' if th <= 40 else 'persist50'] >= 2 and f['max_vrot'] >= th) / max(1, len(pos))
            pf2 = sum(1 for f in neg if f['persist40' if th <= 40 else 'persist50'] >= 2 and f['max_vrot'] >= th) / max(1, len(neg))
            lines.append(f"    >={th} kt: hits {100 * ph:4.0f}% vs FA {100 * pf:4.0f}%   |"
                         f" sustained: {100 * ph2:4.0f}% vs {100 * pf2:4.0f}%")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', default='tornado_predictions.db')
    ap.add_argument('--pilot', action='store_true')
    ap.add_argument('--full', action='store_true')
    ap.add_argument('--spc-anchor', choices=['utc', 'cst', 'auto'], default='auto')
    ap.add_argument('--workers', type=int, default=4)
    ap.add_argument('--hits', type=int, default=80)
    ap.add_argument('--fas', type=int, default=100)
    ap.add_argument('--spc', type=int, default=100)
    args = ap.parse_args()

    started = datetime.now(timezone.utc)

    if args.pilot:
        # Anchoring pilot: same recent SPC events under both time conventions.
        hits, fas, spc_utc = load_cohorts(args.db, 0, 0, 12, 'utc')
        _, _, spc_cst = load_cohorts(args.db, 0, 0, 12, 'cst')
        offs = list(range(-45, 31, 5))
        print(f"PILOT: {len(spc_utc)} SPC events, both anchorings, offsets {offs[0]}..{offs[-1]}")
        r_utc = run_events(spc_utc, offs, args.workers, 'utc')
        r_cst = run_events(spc_cst, offs, args.workers, 'cst')
        d_utc = sum(1 for e in r_utc if e['status'] == 'ok' and features(e)['n_det'] > 0)
        d_cst = sum(1 for e in r_cst if e['status'] == 'ok' and features(e)['n_det'] > 0)
        print(f"\nPILOT RESULT: detections utc={d_utc} cst={d_cst} of {len(spc_utc)}")
        print("winner:", 'utc' if d_utc >= d_cst else 'cst')
        return

    spc_anchor = args.spc_anchor if args.spc_anchor != 'auto' else 'utc'
    hits, fas, spc = load_cohorts(args.db, args.hits, args.fas, args.spc, spc_anchor)
    print(f"FULL RUN: hits={len(hits)} fas={len(fas)} spc={len(spc)} "
          f"(spc anchor={spc_anchor}, workers={args.workers})", flush=True)

    offs_decision = list(range(-10, 51, 5))    # Test 1: decision-anchored
    offs_truth = list(range(-45, 31, 5))       # Test 2: ground-truth-anchored

    r_hits = run_events(hits, offs_decision, args.workers, 'hits')
    r_fas = run_events(fas, offs_decision, args.workers, 'fas')
    r_spc = run_events(spc, offs_truth, args.workers, 'spc')

    report = ["# N0G rotation backtest — " + started.strftime('%Y-%m-%d %H:%MZ'),
              f"windows: decision {offs_decision[0]}..{offs_decision[-1]} min, "
              f"truth {offs_truth[0]}..{offs_truth[-1]} min; spc_anchor={spc_anchor}; "
              f"site range cap {MAX_SITE_KM:.0f} km; granule tolerance {GRANULE_TOL_S}s"]
    report.append(summarize("Test 1 — decision-anchored: validated hits vs false alarms",
                            r_hits, r_fas))
    report.append(summarize("Test 2 — ground-truth-anchored: SPC tornado reports",
                            r_spc, None))
    text = "\n".join(report)
    print(text)

    os.makedirs('reports', exist_ok=True)
    stamp = started.strftime('%Y%m%d_%H%M')
    with open(f'reports/backtest_vrot_n0g_{stamp}.json', 'w') as f:
        json.dump({'meta': {'started': started.isoformat(), 'spc_anchor': spc_anchor,
                            'offsets_decision': offs_decision, 'offsets_truth': offs_truth},
                   'hits': r_hits, 'fas': r_fas, 'spc': r_spc}, f, indent=1, default=str)
    with open(f'reports/backtest_vrot_n0g_{stamp}.md', 'w') as f:
        f.write(text + "\n")
    print(f"\nwrote reports/backtest_vrot_n0g_{stamp}.json and .md "
          f"({(datetime.now(timezone.utc) - started).total_seconds() / 60:.1f} min)")


if __name__ == '__main__':
    main()
