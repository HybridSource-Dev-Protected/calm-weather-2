#!/usr/bin/env python3
"""CALM verification harness — the single source of truth for model skill.

READ-ONLY. Opens the predictions DB in read-only mode and issues only SELECTs;
it never writes to the live DB. Produces an event-level (deduplicated),
SPC-anchored skill report so model versions can be compared apples-to-apples.

Sections
  1. Operational skill   — event-level POD/FAR/CSI (dedup + real spc_fn FNs),
                           by tier, lead time, calibration, AUPRC. Mirrors the
                           canonical /api/model/accuracy methodology.
  2. Rotation split      — false-alarm rate of moderate+ predictions split by
                           vrot_override (the input to the future rotation-gate
                           decision: are rotation-confirmed predictions cleaner?).
  3. Uncertainty coverage— MC-dropout band stats from the mc_* columns (Part A.2).
                           Accumulates as ML predictions are stored.
  4. Frozen benchmark    — labeled_events (real features + SPC labels, excluded=0):
                           class balance, calibration, AUPRC, and POD/FAR/CSI at
                           several thresholds. This is the leakage-free set a
                           retrained model must beat. Use --freeze to snapshot it.

Usage
  python scripts/verify_skill.py [--days 90] [--db tornado_predictions.db]
                                 [--report PATH.md] [--freeze PATH.json]
"""
import argparse
import json
import math
import os
import sqlite3
from datetime import datetime, timedelta, timezone

OUTCOME_PRIORITY = {"hit": 0, "false_alarm": 1, "no_event": 2}
TIERS = ("moderate", "high", "extreme")


def connect_ro(db_path: str) -> sqlite3.Connection:
    """Open read-only. Falls back to a normal connection (SELECT-only by code)
    if the platform/WAL can't satisfy the ro URI."""
    uri = f"file:{os.path.abspath(db_path)}?mode=ro"
    try:
        return sqlite3.connect(uri, uri=True)
    except sqlite3.OperationalError:
        return sqlite3.connect(db_path)


# ── helpers ──────────────────────────────────────────────────────────────────
def _auprc(pairs):
    """Area under the precision-recall curve. pairs = [(prob, is_positive), ...]."""
    rows = sorted((p for p in pairs if p[0] is not None), key=lambda x: x[0], reverse=True)
    total_pos = sum(1 for _, y in rows if y)
    if total_pos == 0 or not rows:
        return None
    prec, rec = [1.0], [0.0]
    tp = fp = 0
    for _, y in rows:
        if y:
            tp += 1
        else:
            fp += 1
        prec.append(tp / (tp + fp))
        rec.append(tp / total_pos)
    return round(sum((rec[i] - rec[i - 1]) * (prec[i] + prec[i - 1]) / 2 for i in range(1, len(rec))), 4)


def _calibration(pairs, edges=((0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 0.9), (0.9, 1.01))):
    out = []
    for lo, hi in edges:
        b = [y for p, y in pairs if p is not None and lo <= p < hi]
        out.append({"range": f"{int(lo*100)}-{int(min(hi,1)*100)}%", "n": len(b),
                    "observed": round(sum(b) / len(b), 3) if b else None})
    return out


def _skill(tp, fp, fn):
    pod = round(tp / (tp + fn), 3) if (tp + fn) else None
    far = round(fp / (tp + fp), 3) if (tp + fp) else None
    csi = round(tp / (tp + fp + fn), 3) if (tp + fp + fn) else None
    bias = round((tp + fp) / (tp + fn), 3) if (tp + fn) else None
    return {"hits": tp, "false_alarms": fp, "misses": fn, "pod": pod, "far": far, "csi": csi, "bias": bias}


# ── Section 1: operational event-level skill ────────────────────────────────
def operational_skill(conn, since_iso, since_date):
    rows = conn.execute(
        """SELECT p.risk_level, vr.outcome, p.lat, p.lon, date(p.prediction_time)
           FROM validation_results vr JOIN predictions p ON vr.prediction_id = p.id
           WHERE p.is_ml_prediction = 1 AND vr.validated_at > ?""", (since_iso,)).fetchall()

    event_best = {}  # (grid_lat, grid_lon, day) -> (risk, outcome)
    for risk, outcome, lat, lon, day in rows:
        if lat is None or lon is None:
            continue
        key = (round(lat / 0.4) * 0.4, round(lon / 0.4) * 0.4, day)
        prev = event_best.get(key)
        if prev is None or OUTCOME_PRIORITY.get(outcome, 9) < OUTCOME_PRIORITY.get(prev[1], 9):
            event_best[key] = (risk, outcome)

    # Events CALM was switched off for are excluded: it never saw them, so they
    # measure downtime, not skill. Declared windows only (utils/maintenance.py).
    fn_total = conn.execute(
        "SELECT COUNT(*) FROM labeled_events WHERE source='spc_fn' AND event_date >= ? "
        "AND COALESCE(maintenance_note,'') = ''",
        (since_date,)).fetchone()[0] or 0
    fn_maintenance = conn.execute(
        "SELECT COUNT(*) FROM labeled_events WHERE source='spc_fn' AND event_date >= ? "
        "AND COALESCE(maintenance_note,'') <> ''",
        (since_date,)).fetchone()[0] or 0

    by_tier = {}
    for risk in TIERS:
        cells = [o for (_, _, _), (r, o) in event_best.items() if r == risk]
        tp = sum(1 for o in cells if o == "hit")
        fp = sum(1 for o in cells if o == "false_alarm")
        by_tier[risk] = _skill(tp, fp, fn_total // 3)  # FN can't be attributed to a tier

    # Overall counts only actionable (moderate+) predictions as positives, matching
    # the canonical /api/model/accuracy definition — low-risk "hits" are not alerts.
    tp = sum(by_tier[t]["hits"] for t in TIERS)
    fp = sum(by_tier[t]["false_alarms"] for t in TIERS)
    overall = _skill(tp, fp, fn_total)

    # event-area false alarms (~2° boxes) so one broad bust ≠ dozens of cells
    fa_boxes = {(round(g[0] / 2) * 2, round(g[1] / 2) * 2, g[2])
                for g, (r, o) in event_best.items() if o == "false_alarm"}

    # calibration + AUPRC from probabilities of validated ML predictions
    cal_rows = conn.execute(
        """SELECT p.probability, vr.outcome FROM validation_results vr
           JOIN predictions p ON vr.prediction_id = p.id
           WHERE p.is_ml_prediction = 1 AND vr.validated_at > ? AND p.probability IS NOT NULL""",
        (since_iso,)).fetchall()
    pairs = [(p, 1 if o == "hit" else 0) for p, o in cal_rows]

    # lead-time buckets for hits
    lt = [r[0] for r in conn.execute(
        """SELECT vr.time_error_minutes FROM validation_results vr
           JOIN predictions p ON vr.prediction_id = p.id
           WHERE p.is_ml_prediction = 1 AND vr.outcome='hit' AND vr.validated_at > ?
             AND vr.time_error_minutes IS NOT NULL""", (since_iso,)).fetchall()]
    buckets = {"negative": 0, "0_30": 0, "30_60": 0, "60_120": 0, "120_plus": 0}
    for m in lt:
        buckets["negative" if m < 0 else "0_30" if m < 30 else "30_60" if m < 60
                else "60_120" if m < 120 else "120_plus"] += 1
    adv = round((buckets["0_30"] + buckets["30_60"]) / len(lt) * 100, 1) if lt else None

    spc_total = conn.execute(
        "SELECT COUNT(*) FROM spc_reports WHERE report_date >= ?", (since_date,)).fetchone()[0]
    spc_maintenance = conn.execute(
        "SELECT COUNT(*) FROM spc_reports WHERE report_date >= ? "
        "AND COALESCE(maintenance_note,'') <> ''", (since_date,)).fetchone()[0]

    return {"events": len(event_best), "overall": overall, "by_tier": by_tier,
            "fn_total": fn_total, "fn_maintenance": fn_maintenance,
            "event_area_false_alarms": len(fa_boxes),
            "spc_reports": spc_total, "spc_maintenance": spc_maintenance,
            "maintenance_windows": maintenance_windows(conn, since_date),
            "calibration": _calibration(pairs), "auprc": _auprc(pairs),
            "lead_time": buckets, "advance_warning_pct": adv, "n_hit_leadtimes": len(lt)}


def maintenance_windows(conn, since_date):
    """Declared downtime overlapping the report period (utils/maintenance.py)."""
    try:
        rows = conn.execute(
            "SELECT start_utc, end_utc, note FROM maintenance_windows "
            "WHERE date(end_utc) >= ? ORDER BY start_utc", (since_date,)).fetchall()
    except sqlite3.Error:
        return []
    out = []
    for start, end, note in rows:
        hours = None
        try:
            s_dt = datetime.fromisoformat(str(start).replace("Z", "+00:00"))
            e_dt = datetime.fromisoformat(str(end).replace("Z", "+00:00"))
            hours = round((e_dt - s_dt).total_seconds() / 3600, 1)
        except ValueError:
            pass
        out.append({"start": start, "end": end, "hours": hours, "note": note})
    return out


# ── Section 2: rotation (vrot_override) false-alarm split ────────────────────
def rotation_split(conn, since_iso):
    out = {}
    for label, val in (("vrot_override", 1), ("no_override", 0)):
        r = conn.execute(
            """SELECT validation_outcome, COUNT(*) FROM predictions
               WHERE is_ml_prediction=1 AND COALESCE(vrot_override,0)=?
                 AND risk_level IN ('moderate','high','extreme')
                 AND timestamp > ? AND validation_outcome IN ('hit','false_alarm')
               GROUP BY validation_outcome""", (val, since_iso)).fetchall()
        d = {o: c for o, c in r}
        hit, fa = d.get("hit", 0), d.get("false_alarm", 0)
        out[label] = {"hits": hit, "false_alarms": fa,
                      "far": round(fa / (hit + fa), 3) if (hit + fa) else None, "n": hit + fa}
    return out  # NOTE: prediction-row level (relative comparison), not event-deduped


# ── Section 3: MC-dropout band coverage (Part A.2 columns) ───────────────────
def uncertainty_coverage(conn, since_iso):
    rows = conn.execute(
        """SELECT mc_mean, mc_std, mc_p10, mc_p90, validation_outcome FROM predictions
           WHERE is_ml_prediction=1 AND mc_p10 IS NOT NULL AND timestamp > ?""",
        (since_iso,)).fetchall()
    if not rows:
        return {"n": 0, "note": "No MC bands stored yet (Part A.2 just deployed). Re-run as ML predictions accumulate."}
    widths = [(p90 - p10) for _mn, _sd, p10, p90, _o in rows if p10 is not None and p90 is not None]
    scored = [(mn, 1 if o == "hit" else 0) for mn, _, _, _, o in rows if o in ("hit", "false_alarm")]
    return {
        "n": len(rows), "n_scored": len(scored),
        "avg_band_width": round(sum(widths) / len(widths), 3) if widths else None,
        "avg_mc_mean_hits": round(sum(m for m, y in scored if y) / max(1, sum(y for _, y in scored)), 3) if any(y for _, y in scored) else None,
        "avg_mc_mean_falsealarms": round(sum(m for m, y in scored if not y) / max(1, sum(1 for _, y in scored if not y)), 3) if any(not y for _, y in scored) else None,
    }


# ── Section 4: frozen labeled_events benchmark (leakage-free eval set) ───────
def benchmark(conn, freeze_path=None):
    rows = conn.execute(
        """SELECT id, source, event_date, tornado, probability_predicted,
                  cape, helicity, stp, scp, srh_01km, wind_shear, lapse_rate
           FROM labeled_events
           WHERE COALESCE(excluded,0)=0 AND probability_predicted IS NOT NULL""").fetchall()
    if not rows:
        return {"n": 0, "note": "No usable labeled_events rows (excluded=0, prob not null)."}
    pairs = [(r[4], int(r[3] or 0)) for r in rows]
    n, pos = len(pairs), sum(y for _, y in pairs)
    thresholds = {}
    for t in (0.3, 0.4, 0.5):
        tp = sum(1 for p, y in pairs if p >= t and y)
        fp = sum(1 for p, y in pairs if p >= t and not y)
        fn = sum(1 for p, y in pairs if p < t and y)
        thresholds[f"{t:.1f}"] = _skill(tp, fp, fn)
    if freeze_path:
        cols = ["id", "source", "event_date", "tornado", "probability_predicted",
                "cape", "helicity", "stp", "scp", "srh_01km", "wind_shear", "lapse_rate"]
        with open(freeze_path, "w") as f:
            json.dump({"created_utc": _now(), "n": n, "rows": [dict(zip(cols, r)) for r in rows]}, f)
    return {"n": n, "positives": pos, "positive_rate": round(pos / n, 4),
            "auprc": _auprc(pairs), "calibration": _calibration(pairs), "thresholds": thresholds,
            "frozen_to": freeze_path}


def _now():
    # epoch passed via arg would break determinism in tests; fine for a CLI tool
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── report rendering ─────────────────────────────────────────────────────────
def render(rep, days):
    L = []
    o = rep["operational"]
    L.append(f"# CALM skill report — last {days} days  ({_now()})")
    L.append("\n## 1. Operational skill (event-level, SPC-anchored)")
    L.append(f"- events evaluated: {o['events']}  |  SPC reports in window: {o['spc_reports']}  |  missed (spc_fn): {o['fn_total']}")
    for w in o.get("maintenance_windows", []):
        L.append(f"- maintenance window {w['start']} to {w['end']} ({w['hours']}h): {w['note']}")
    if o.get("spc_maintenance") or o.get("fn_maintenance"):
        L.append(f"  - excluded as downtime, not skill: {o.get('spc_maintenance', 0)} SPC reports, "
                 f"{o.get('fn_maintenance', 0)} false negatives")
    ov = o["overall"]
    L.append(f"- OVERALL  POD={ov['pod']}  FAR={ov['far']}  CSI={ov['csi']}  bias={ov['bias']}  "
             f"(hits={ov['hits']} false_alarms={ov['false_alarms']} misses={ov['misses']})")
    L.append(f"- event-area false alarms (~2° boxes): {o['event_area_false_alarms']}  |  AUPRC={o['auprc']}")
    for t in TIERS:
        m = o["by_tier"][t]
        L.append(f"  - {t:<9} POD={m['pod']} FAR={m['far']} CSI={m['csi']} (hits={m['hits']} fa={m['false_alarms']})")
    L.append(f"- advance-warning (0–60min) share of hits: {o['advance_warning_pct']}%  "
             f"(lead-time buckets {o['lead_time']}, n={o['n_hit_leadtimes']})")
    L.append("- calibration (predicted → observed hit rate): " +
             ", ".join(f"{c['range']}:{c['observed']}(n={c['n']})" for c in o["calibration"]))

    r = rep["rotation"]
    L.append("\n## 2. Rotation split — moderate+ false-alarm rate by vrot_override (row-level)")
    for k in ("vrot_override", "no_override"):
        m = r[k]
        L.append(f"- {k:<13} FAR={m['far']}  (hits={m['hits']} false_alarms={m['false_alarms']} n={m['n']})")
    L.append("  → if vrot_override FAR << no_override FAR, gating moderate+ on rotation should cut FAR with little POD loss.")

    u = rep["uncertainty"]
    L.append("\n## 3. MC-dropout band coverage (Part A.2)")
    if u.get("n"):
        L.append(f"- bands stored: {u['n']}  avg width: {u['avg_band_width']}  "
                 f"mc_mean(hits)={u['avg_mc_mean_hits']} vs mc_mean(false_alarms)={u['avg_mc_mean_falsealarms']}")
    else:
        L.append(f"- {u['note']}")

    b = rep["benchmark"]
    L.append("\n## 4. Frozen benchmark — labeled_events (real features + SPC labels, excluded=0)")
    if b.get("n"):
        L.append(f"- n={b['n']}  positives={b['positives']} ({b['positive_rate']*100:.1f}%)  AUPRC={b['auprc']}")
        L.append("- POD/FAR/CSI by threshold: " +
                 ", ".join(f"@{t}:POD={m['pod']}/FAR={m['far']}/CSI={m['csi']}" for t, m in b["thresholds"].items()))
        L.append("- calibration: " + ", ".join(f"{c['range']}:{c['observed']}(n={c['n']})" for c in b["calibration"]))
        if b.get("frozen_to"):
            L.append(f"- frozen cohort written to: {b['frozen_to']}  ← a retrained model must beat these numbers on this exact set")
    else:
        L.append(f"- {b['note']}")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="CALM read-only skill verification harness")
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--db", default=os.getenv("DB_PATH", "tornado_predictions.db"))
    ap.add_argument("--report", help="write the markdown report to this path")
    ap.add_argument("--json", help="write the raw report dict as JSON to this path")
    ap.add_argument("--freeze", help="snapshot the labeled_events benchmark cohort to this JSON path")
    args = ap.parse_args()

    since_dt = datetime.now(timezone.utc) - timedelta(days=args.days)
    since_iso, since_date = since_dt.isoformat(), since_dt.strftime("%Y-%m-%d")

    conn = connect_ro(args.db)
    try:
        rep = {
            "operational": operational_skill(conn, since_iso, since_date),
            "rotation": rotation_split(conn, since_iso),
            "uncertainty": uncertainty_coverage(conn, since_iso),
            "benchmark": benchmark(conn, args.freeze),
        }
    finally:
        conn.close()

    md = render(rep, args.days)
    print(md)
    if args.report:
        with open(args.report, "w") as f:
            f.write(md + "\n")
    if args.json:
        with open(args.json, "w") as f:
            json.dump(rep, f, indent=2)


if __name__ == "__main__":
    main()
