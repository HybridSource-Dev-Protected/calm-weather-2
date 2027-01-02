"""NWS vs CALM reconciliation builder. Read-only."""
import sqlite3
import math
import json
from datetime import datetime, timedelta, timezone
from collections import defaultdict, Counter

DB = "tornado_predictions.db"
WINDOW_DAYS = 7
END = datetime(2026, 4, 27, tzinfo=timezone.utc)
START = END - timedelta(days=WINDOW_DAYS)
PROB_THRESHOLD = 0.30
CELL_KM = 50.0
TRUTH_SLOP_MIN = 30


def parse_ts(s):
    if not s:
        return None
    s = s.strip()
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        try:
            dt = datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            return dt
        except Exception:
            return None


def cell_of(lat, lon):
    """50km grid cell key. Approx: 1 deg lat = 111 km."""
    if lat is None or lon is None:
        return None
    lat_size = CELL_KM / 111.0
    lon_size = CELL_KM / (111.0 * max(0.1, math.cos(math.radians(lat))))
    return (round(lat / lat_size), round(lon / lon_size))


def hour_of(dt):
    return dt.replace(minute=0, second=0, microsecond=0)


def main():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row

    calm_fired = defaultdict(list)  # (cell, hour) -> [pred rows]
    nws_fired = defaultdict(list)
    truth = defaultdict(list)
    truth_by_cell = defaultdict(list)  # for ±30min slop matching by cell

    # CALM predictions
    for r in c.execute(
        "SELECT id,timestamp,lat,lon,probability,location,nws_alert "
        "FROM predictions WHERE timestamp >= ? AND probability >= ?",
        (START.isoformat(), PROB_THRESHOLD),
    ):
        ts = parse_ts(r["timestamp"])
        if not ts or ts < START or ts > END:
            continue
        cell = cell_of(r["lat"], r["lon"])
        if cell is None:
            continue
        calm_fired[(cell, hour_of(ts))].append(dict(r))

    # NWS tornado warnings — use 'sent' as fired time, expand to all hours until expires
    for r in c.execute(
        "SELECT id,event,sent,effective,expires,state,lat,lon,area_desc "
        "FROM nws_tornado_warnings WHERE sent >= ?",
        ((START - timedelta(days=1)).isoformat(),),
    ):
        sent = parse_ts(r["sent"]) or parse_ts(r["effective"])
        exp = parse_ts(r["expires"])
        if not sent or sent > END:
            continue
        if exp is None:
            exp = sent + timedelta(hours=1)
        # truncate
        s = max(sent, START)
        e = min(exp, END)
        if e < s:
            continue
        cell = cell_of(r["lat"], r["lon"])
        if cell is None:
            continue
        # add for each hour overlapped
        h = hour_of(s)
        while h <= e:
            nws_fired[(cell, h)].append(dict(r))
            h += timedelta(hours=1)

    # SPC reports - report_date + report_time. report_time often "HH:MM" CST/local; treat as UTC-ish best effort
    for r in c.execute(
        "SELECT id,report_date,report_time,lat,lon,state,county,ef_rating "
        "FROM spc_reports WHERE report_date >= ?",
        ((START - timedelta(days=1)).date().isoformat(),),
    ):
        dstr = r["report_date"]
        tstr = (r["report_time"] or "0000").strip().replace(":", "")
        if len(tstr) < 4:
            tstr = tstr.zfill(4)
        try:
            hh, mm = int(tstr[:2]), int(tstr[2:4])
            # SPC report_time is in UTC (per SPC storm reports convention)
            dt = datetime.strptime(dstr, "%Y-%m-%d").replace(hour=hh, minute=mm, tzinfo=timezone.utc)
        except Exception:
            continue
        if dt < START - timedelta(hours=1) or dt > END + timedelta(hours=1):
            continue
        cell = cell_of(r["lat"], r["lon"])
        if cell is None:
            continue
        rec = dict(r)
        rec["_dt"] = dt
        truth[(cell, hour_of(dt))].append(rec)
        truth_by_cell[cell].append(rec)

    # Build the cell-hour universe
    keys = set(calm_fired.keys()) | set(nws_fired.keys()) | set(truth.keys())
    # Add neighboring cells too? skip — keep grid simple; note caveat.

    def has_truth(cell, hour):
        # ±30min slop in cell
        for rec in truth_by_cell.get(cell, []):
            if abs((rec["_dt"] - hour).total_seconds()) <= (60 + TRUTH_SLOP_MIN) * 60:
                # within hour ± slop
                if hour <= rec["_dt"] < hour + timedelta(hours=1) or \
                   abs((rec["_dt"] - hour).total_seconds()) <= TRUTH_SLOP_MIN * 60 or \
                   abs((rec["_dt"] - (hour + timedelta(hours=1))).total_seconds()) <= TRUTH_SLOP_MIN * 60:
                    return rec
        return None

    buckets = Counter()
    examples = defaultdict(list)
    state_stats = defaultdict(lambda: {"edge": 0, "gap": 0, "fa": 0, "joint": 0})

    # For all cell-hours where ANY of CALM/NWS/truth happened
    for key in keys:
        cell, hour = key
        c_fired = key in calm_fired
        n_fired = key in nws_fired
        t = has_truth(cell, hour)
        t_hit = t is not None

        if c_fired and n_fired and t_hit:
            buckets["both_correct"] += 1
            state = t.get("state") if t else None
            if state:
                state_stats[state]["joint"] += 1
            examples["both_correct"].append((cell, hour, t))
        elif c_fired and not n_fired and t_hit:
            buckets["calm_only_hit"] += 1
            state = t.get("state") if t else None
            if state:
                state_stats[state]["edge"] += 1
            examples["calm_only_hit"].append((cell, hour, t, calm_fired[key][0]))
        elif not c_fired and n_fired and t_hit:
            buckets["nws_only_hit"] += 1
            state = t.get("state") if t else None
            if state:
                state_stats[state]["gap"] += 1
            examples["nws_only_hit"].append((cell, hour, t, nws_fired[key][0]))
        elif not c_fired and not n_fired and t_hit:
            buckets["both_missed"] += 1
            examples["both_missed"].append((cell, hour, t))
        elif c_fired and n_fired and not t_hit:
            buckets["joint_fa"] += 1
        elif c_fired and not n_fired and not t_hit:
            buckets["calm_only_fa"] += 1
            p = calm_fired[key][0]
            examples["calm_only_fa"].append((cell, hour, p))
            # state unknown
        elif not c_fired and n_fired and not t_hit:
            buckets["nws_only_fa"] += 1
            n = nws_fired[key][0]
            st = n.get("state")
            if st:
                state_stats[st]["fa"] += 0  # NWS-FA not tracked per state for CALM edge; ignore

    # Lead time on joint hits: when both fired AND truth occurred, who fired first
    lead_diffs = []
    for key, t_list in truth.items():
        if key in calm_fired and key in nws_fired:
            preds = calm_fired[key]
            warns = nws_fired[key]
            # earliest CALM prediction time and earliest NWS sent
            try:
                p_first = min(parse_ts(p["timestamp"]) for p in preds if parse_ts(p["timestamp"]))
                n_first = min(parse_ts(w["sent"]) for w in warns if parse_ts(w["sent"]))
                # find truth dt in this key
                t_dt = min(r["_dt"] for r in t_list)
                lead_calm = (t_dt - p_first).total_seconds() / 60.0
                lead_nws = (t_dt - n_first).total_seconds() / 60.0
                lead_diffs.append((lead_calm, lead_nws, lead_calm - lead_nws))
            except Exception:
                pass

    return {
        "window": (START.isoformat(), END.isoformat()),
        "buckets": dict(buckets),
        "examples": examples,
        "state_stats": dict(state_stats),
        "lead_diffs": lead_diffs,
        "total_truth_events": sum(len(v) for v in truth.values()),
        "total_calm_cellhours": len(calm_fired),
        "total_nws_cellhours": len(nws_fired),
    }


if __name__ == "__main__":
    out = main()
    print(json.dumps({
        "window": out["window"],
        "buckets": out["buckets"],
        "totals": {
            "truth_events": out["total_truth_events"],
            "calm_cellhours": out["total_calm_cellhours"],
            "nws_cellhours": out["total_nws_cellhours"],
            "lead_pairs": len(out["lead_diffs"]),
        },
        "state_stats": out["state_stats"],
    }, indent=2, default=str))

    # Persist examples for report
    import pickle
    with open("scripts/_recon_data.pkl", "wb") as f:
        pickle.dump(out, f)
