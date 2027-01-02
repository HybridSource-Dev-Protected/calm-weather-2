"""CIN / elevated-storm backtest (read-only experiment, 2026-08-08).

Hypothesis: CALM's dominant false-alarm cohort is overnight *elevated*
convection (stable boundary layer -> tornadogenesis suppressed) that the
model can't see because the feature vector lacks CIN/LCL.  Test: fetch
archived hourly convective_inhibition + lifted_index (+ cape as control)
from Open-Meteo's historical-forecast API for every validated moderate+
prediction row in the last 90 days, and measure hit-vs-FA separation.

DB opened read-only.  API responses cached to cin_cache.json so reruns
are free.  Output: distribution stats, suppression-threshold sweep, and a
stacked corroboration-score sweep (CIN + diurnal + nws_alert + ProbTor).
"""
import json
import os
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone

DB = r"C:\Users\Mark\Documents\Development\CALM\CALM\CALM-main\tornado_predictions.db"
CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cin_cache.json")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cin_cohort.json")
API = "https://historical-forecast-api.open-meteo.com/v1/forecast"
HOURLY = "convective_inhibition,lifted_index,cape"
BATCH = 40          # locations per request (same date)
GRID = 0.1          # dedupe locations to ~11 km for the API fetch


def parse_dt(s):
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def fetch_day(date_str, locs, cache):
    """Fetch hourly vars for a list of (rlat, rlon) on one UTC date. Returns via cache."""
    todo = [(a, b) for (a, b) in locs if f"{date_str}|{a}|{b}" not in cache]
    for i in range(0, len(todo), BATCH):
        chunk = todo[i:i + BATCH]
        params = {
            "latitude": ",".join(str(a) for a, _ in chunk),
            "longitude": ",".join(str(b) for _, b in chunk),
            "start_date": date_str, "end_date": date_str,
            "hourly": HOURLY, "timezone": "UTC",
        }
        url = API + "?" + urllib.parse.urlencode(params)
        for attempt in range(4):
            try:
                with urllib.request.urlopen(url, timeout=45) as r:
                    data = json.loads(r.read().decode())
                break
            except Exception as e:
                if attempt == 3:
                    print(f"  FETCH FAILED {date_str} chunk {i}: {e}", file=sys.stderr)
                    data = None
                else:
                    time.sleep(2 * (attempt + 1))
        if data is None:
            continue
        if isinstance(data, dict):
            data = [data]
        for (a, b), loc_data in zip(chunk, data):
            h = loc_data.get("hourly", {})
            cache[f"{date_str}|{a}|{b}"] = {
                "cin": h.get("convective_inhibition"),
                "li": h.get("lifted_index"),
                "cape": h.get("cape"),
            }
        time.sleep(0.25)


def main():
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    c = conn.cursor()
    since = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()
    rows = c.execute(
        """SELECT id, timestamp, lat, lon, validation_outcome, risk_level, nws_alert
           FROM predictions
           WHERE is_ml_prediction=1 AND validation_outcome IN ('hit','false_alarm')
             AND risk_level IN ('moderate','high','extreme') AND timestamp >= ?""",
        (since,)).fetchall()
    print(f"validated moderate+ rows: {len(rows)}")

    # ProbTor tight join (±45 min / 0.3°), reused from earlier analysis
    obs = []
    for ts, lat, lon, pt in c.execute(
            "SELECT observed_utc, lat, lon, probtor FROM azshear_observations"):
        t = parse_dt(ts)
        if t:
            obs.append((t, lat, lon, pt))
    ogrid = defaultdict(list)
    for o in obs:
        ogrid[(round(o[1] * 2), round(o[2] * 2))].append(o)

    def probtor_for(t, lat, lon):
        best = None
        for gy in (round(lat * 2) - 1, round(lat * 2), round(lat * 2) + 1):
            for gx in (round(lon * 2) - 1, round(lon * 2), round(lon * 2) + 1):
                for (ot, olat, olon, opt) in ogrid.get((gy, gx), ()):
                    if abs(olat - lat) < 0.3 and abs(olon - lon) < 0.3:
                        d = abs((ot - t).total_seconds())
                        if d <= 45 * 60 and (best is None or d < best[0]):
                            best = (d, opt)
        return best[1] if best else None

    cache = {}
    if os.path.exists(CACHE):
        with open(CACHE) as f:
            cache = json.load(f)

    # unique (date, rounded loc) for the API
    by_date = defaultdict(set)
    keyed = []
    for (pid, ts, lat, lon, outc, risk, alert) in rows:
        t = parse_dt(ts)
        if not t:
            continue
        rlat, rlon = round(round(lat / GRID) * GRID, 1), round(round(lon / GRID) * GRID, 1)
        dstr = t.strftime("%Y-%m-%d")
        by_date[dstr].add((rlat, rlon))
        keyed.append((pid, t, lat, lon, outc, risk, alert, dstr, rlat, rlon))

    total_locs = sum(len(v) for v in by_date.values())
    print(f"unique date-locations to fetch: {total_locs} across {len(by_date)} dates")
    for n, (dstr, locs) in enumerate(sorted(by_date.items())):
        fetch_day(dstr, sorted(locs), cache)
        if n % 10 == 0:
            print(f"  {n}/{len(by_date)} dates done", flush=True)
            with open(CACHE, "w") as f:
                json.dump(cache, f)
    with open(CACHE, "w") as f:
        json.dump(cache, f)
    print(f"cache entries: {len(cache)}")

    cohort = []
    for (pid, t, lat, lon, outc, risk, alert, dstr, rlat, rlon) in keyed:
        e = cache.get(f"{dstr}|{rlat}|{rlon}")
        if not e or not e.get("cin"):
            continue
        hr = t.hour
        try:
            cin = e["cin"][hr]
            li = e["li"][hr] if e.get("li") else None
            cape = e["cape"][hr] if e.get("cape") else None
        except (IndexError, TypeError):
            continue
        if cin is None:
            continue
        cohort.append({
            "id": pid, "utc": t.isoformat(), "hour": hr, "lat": lat, "lon": lon,
            "outcome": outc, "risk": risk, "nws_alert": alert,
            "cin": abs(cin), "li": li, "cape": cape,
            "night": not (13 <= hr <= 23),
            "probtor": probtor_for(t, lat, lon),
        })
    with open(OUT, "w") as f:
        json.dump(cohort, f)
    hits = [r for r in cohort if r["outcome"] == "hit"]
    fas = [r for r in cohort if r["outcome"] == "false_alarm"]
    print(f"\ncohort with CIN: {len(cohort)} rows ({len(hits)} hits, {len(fas)} FAs)")

    def qs(vals):
        vals = sorted(vals)
        if not vals:
            return "n=0"
        q = lambda p: vals[min(len(vals) - 1, int(p * len(vals)))]
        return f"n={len(vals)} p25={q(.25):.0f} p50={q(.5):.0f} p75={q(.75):.0f} p90={q(.9):.0f}"

    print("\n== |CIN| J/kg ==")
    print("  hits:", qs([r["cin"] for r in hits]))
    print("  FAs :", qs([r["cin"] for r in fas]))
    print("== |CIN| night only ==")
    print("  hits:", qs([r["cin"] for r in hits if r["night"]]))
    print("  FAs :", qs([r["cin"] for r in fas if r["night"]]))
    print("== lifted index ==")
    print("  hits:", qs([r["li"] for r in hits if r["li"] is not None]))
    print("  FAs :", qs([r["li"] for r in fas if r["li"] is not None]))

    print("\n== suppression sweep: drop rows with |CIN| >= thr ==")
    print("thr | hits kept | FAs kept | FAR after")
    for thr in (25, 50, 75, 100, 150, 200):
        hk = sum(1 for r in hits if r["cin"] < thr)
        fk = sum(1 for r in fas if r["cin"] < thr)
        if hk + fk:
            print(f"{thr:3} | {hk}/{len(hits)} ({hk/max(1,len(hits)):.0%}) | "
                  f"{fk}/{len(fas)} ({fk/max(1,len(fas)):.0%}) | {fk/(fk+hk):.3f}")

    print("\n== stacked corroboration score ==")
    print("score = (|CIN|<50) + (day) + (nws_alert) + (probtor>=3)  [0-4]")
    def score(r):
        s = 0
        s += 1 if r["cin"] < 50 else 0
        s += 1 if not r["night"] else 0
        s += 1 if r["nws_alert"] else 0
        s += 1 if (r["probtor"] or 0) >= 3 else 0
        return s
    for smin in (1, 2, 3):
        hk = sum(1 for r in hits if score(r) >= smin)
        fk = sum(1 for r in fas if score(r) >= smin)
        if hk + fk:
            print(f"require >= {smin}: hits {hk}/{len(hits)} ({hk/max(1,len(hits)):.0%})  "
                  f"FAs {fk}/{len(fas)} ({fk/max(1,len(fas)):.0%})  FAR {fk/(fk+hk):.3f}")
    print("\nwrote cohort ->", OUT)


if __name__ == "__main__":
    main()
