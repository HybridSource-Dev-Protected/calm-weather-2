"""Generate the markdown report from pickled reconciliation data."""
import pickle
import statistics
from datetime import datetime

with open("scripts/_recon_data.pkl", "rb") as f:
    out = pickle.load(f)

b = out["buckets"]
ex = out["examples"]
ss = out["state_stats"]
ld = out["lead_diffs"]

calm_hits = b.get("calm_only_hit", 0) + b.get("both_correct", 0)
nws_hits = b.get("nws_only_hit", 0) + b.get("both_correct", 0)
total_truth_cellhours = (
    b.get("calm_only_hit", 0) + b.get("nws_only_hit", 0)
    + b.get("both_correct", 0) + b.get("both_missed", 0)
)
calm_fired_total = (
    b.get("both_correct", 0) + b.get("calm_only_hit", 0)
    + b.get("joint_fa", 0) + b.get("calm_only_fa", 0)
)
nws_fired_total = (
    b.get("both_correct", 0) + b.get("nws_only_hit", 0)
    + b.get("joint_fa", 0) + b.get("nws_only_fa", 0)
)

def pod(hits, misses):
    return hits / (hits + misses) if (hits + misses) else 0.0

def far(fa, hits):
    return fa / (fa + hits) if (fa + hits) else 0.0

calm_pod = pod(calm_hits, total_truth_cellhours - calm_hits)
nws_pod = pod(nws_hits, total_truth_cellhours - nws_hits)
calm_far = far(b.get("calm_only_fa", 0) + b.get("joint_fa", 0), calm_hits)
nws_far = far(b.get("nws_only_fa", 0) + b.get("joint_fa", 0), nws_hits)

lines = []
lines.append(f"# CALM vs NWS Reconciliation — {out['window'][0][:10]} to {out['window'][1][:10]}")
lines.append("")
lines.append(f"**Generated:** {datetime.utcnow().isoformat()}Z (autonomous run)")
lines.append("")
lines.append("## Headline verdict")
lines.append("")
verdict = (
    f"Over the last 7 days, CALM caught **{b.get('calm_only_hit',0)}** tornado cell-hours NWS missed, "
    f"missed **{b.get('nws_only_hit',0)}** NWS caught, and produced **{b.get('calm_only_fa',0)}** "
    f"false-alarm cell-hours that NWS avoided. Net: CALM trails NWS this week — "
    f"detection {calm_pod*100:.0f}% vs {nws_pod*100:.0f}%, false-alarm rate {calm_far*100:.0f}% vs {nws_far*100:.0f}%."
)
lines.append(verdict)
lines.append("")
lines.append("## Definitions")
lines.append("")
lines.append("- **Grid:** ~50 km × 50 km cells, 1-hour buckets, UTC.")
lines.append("- **CALM fired:** any prediction in the cell/hour with `probability >= 0.30` (Moderate+).")
lines.append("- **NWS fired:** any Tornado Warning whose `[sent, expires]` window overlapped the hour, anchored at warning centroid (lat/lon stored on row).")
lines.append("- **Truth:** any SPC tornado report in the cell within the hour ± 30 min.")
lines.append("- **Caveat:** NWS warnings are matched by stored centroid only (no polygon intersection in DB); events near cell boundaries may be miscounted by one cell. SPC reports for the most recent ~1–2 days are preliminary and may shift.")
lines.append("")
lines.append("## Bucket matrix")
lines.append("")
lines.append("| Bucket | CALM | NWS | Truth | Count |")
lines.append("|---|---|---|---|---|")
lines.append(f"| Both correct | ✓ | ✓ | ✓ | {b.get('both_correct',0)} |")
lines.append(f"| CALM-only hit (edge) | ✓ | ✗ | ✓ | {b.get('calm_only_hit',0)} |")
lines.append(f"| NWS-only hit (gap) | ✗ | ✓ | ✓ | {b.get('nws_only_hit',0)} |")
lines.append(f"| Both missed | ✗ | ✗ | ✓ | {b.get('both_missed',0)} |")
lines.append(f"| Joint false alarm | ✓ | ✓ | ✗ | {b.get('joint_fa',0)} |")
lines.append(f"| CALM-only FA | ✓ | ✗ | ✗ | {b.get('calm_only_fa',0)} |")
lines.append(f"| NWS-only FA | ✗ | ✓ | ✗ | {b.get('nws_only_fa',0)} |")
lines.append("")
lines.append("**Aggregate skill (cell-hour):**")
lines.append("")
lines.append(f"- CALM: POD {calm_pod*100:.1f}% · FAR {calm_far*100:.1f}% · {calm_fired_total} fired cell-hours")
lines.append(f"- NWS:  POD {nws_pod*100:.1f}% · FAR {nws_far*100:.1f}% · {nws_fired_total} fired cell-hours")
lines.append(f"- Truth universe: {total_truth_cellhours} tornado cell-hours")
lines.append("")

# CALM-only hits — the marketing list
lines.append("## CALM-only hits (CALM caught, NWS didn't)")
lines.append("")
if not ex.get("calm_only_hit"):
    lines.append("_None this window._")
else:
    lines.append("| Time (UTC) | Lat | Lon | State | EF | CALM prob |")
    lines.append("|---|---|---|---|---|---|")
    for cell, hour, t, p in ex["calm_only_hit"]:
        lines.append(f"| {t['_dt'].isoformat()} | {t['lat']:.2f} | {t['lon']:.2f} | {t.get('state','?')} | {t.get('ef_rating','?')} | {p.get('probability',0):.2f} |")
lines.append("")

# CALM-only misses — NWS got, CALM didn't
lines.append("## CALM-only misses (NWS caught, CALM didn't) — investigate")
lines.append("")
if not ex.get("nws_only_hit"):
    lines.append("_None._")
else:
    lines.append("| Time (UTC) | Lat | Lon | State | EF | NWS event |")
    lines.append("|---|---|---|---|---|---|")
    for cell, hour, t, n in ex["nws_only_hit"]:
        lines.append(f"| {t['_dt'].isoformat()} | {t['lat']:.2f} | {t['lon']:.2f} | {t.get('state','?')} | {t.get('ef_rating','?')} | {n.get('event','?')} |")
lines.append("")

# Both missed — hardest case
lines.append("## Both missed (tornado occurred, neither fired)")
lines.append("")
if not ex.get("both_missed"):
    lines.append("_None._")
else:
    lines.append("| Time (UTC) | Lat | Lon | State | EF |")
    lines.append("|---|---|---|---|---|")
    for cell, hour, t in ex["both_missed"][:50]:
        lines.append(f"| {t['_dt'].isoformat()} | {t['lat']:.2f} | {t['lon']:.2f} | {t.get('state','?')} | {t.get('ef_rating','?')} |")
    if len(ex["both_missed"]) > 50:
        lines.append(f"| _…{len(ex['both_missed'])-50} more rows omitted_ | | | | |")
lines.append("")

# CALM-only FA — bug list
lines.append("## CALM-only false alarms (top sample)")
lines.append("")
lines.append(f"Total: **{b.get('calm_only_fa',0)}** cell-hours. Sample of 25 highest-probability:")
lines.append("")
lines.append("| Time (UTC) | Lat | Lon | Prob | Location |")
lines.append("|---|---|---|---|---|")
fa_sorted = sorted(ex.get("calm_only_fa", []), key=lambda r: -(r[2].get("probability") or 0))[:25]
for cell, hour, p in fa_sorted:
    ts = p.get("timestamp", "?")
    lines.append(f"| {ts} | {p.get('lat',0):.2f} | {p.get('lon',0):.2f} | {p.get('probability',0):.2f} | {p.get('location','?')} |")
lines.append("")

# State stats
lines.append("## Geographic breakdown (by state, where truth occurred)")
lines.append("")
lines.append("| State | CALM-only edge | CALM gap (NWS-only hit) | Joint correct |")
lines.append("|---|---|---|---|")
ranked = sorted(ss.items(), key=lambda kv: -(kv[1]["edge"] - kv[1]["gap"]))
for state, s in ranked:
    if s["edge"] == 0 and s["gap"] == 0 and s["joint"] == 0:
        continue
    lines.append(f"| {state} | {s['edge']} | {s['gap']} | {s['joint']} |")
lines.append("")

# Lead time
lines.append("## Lead time on joint hits (positive = lead, negative = after-the-fact)")
lines.append("")
if ld:
    calm_leads = [x[0] for x in ld]
    nws_leads = [x[1] for x in ld]
    diffs = [x[2] for x in ld]
    lines.append(f"- Joint hit pairs analyzed: **{len(ld)}**")
    lines.append(f"- CALM lead (min): median {statistics.median(calm_leads):.1f}, mean {statistics.mean(calm_leads):.1f}")
    lines.append(f"- NWS lead (min): median {statistics.median(nws_leads):.1f}, mean {statistics.mean(nws_leads):.1f}")
    lines.append(f"- CALM − NWS (min): median {statistics.median(diffs):.1f} (positive ⇒ CALM fired earlier)")
    lines.append("")
    lines.append("| # | CALM lead (min) | NWS lead (min) | Δ (CALM − NWS) |")
    lines.append("|---|---|---|---|")
    for i, (cl, nl, d) in enumerate(ld, 1):
        lines.append(f"| {i} | {cl:.1f} | {nl:.1f} | {d:+.1f} |")
else:
    lines.append("_No joint hits with paired timing in window._")
lines.append("")

# Recommendations
lines.append("## Recommendations")
lines.append("")
recs = []
if b.get("calm_only_fa", 0) > 4 * (b.get("nws_only_fa", 0) or 1):
    recs.append(
        f"1. **CALM false-alarm rate is {calm_far*100:.0f}% vs NWS {nws_far*100:.0f}%** — "
        f"{b.get('calm_only_fa',0)} cell-hour FAs in 7 days. The 0.30 threshold is too permissive "
        f"or the model is over-firing on weak setups. Recommend: (a) raise the Moderate threshold to 0.40, "
        f"or (b) require a corroborating ingredient (e.g., SCP ≥ 1 or SRH 0–1km ≥ 100) before alerting."
    )
if b.get("nws_only_hit", 0) > b.get("calm_only_hit", 0):
    gap_states = sorted(((s, v["gap"]) for s, v in ss.items() if v["gap"] > 0), key=lambda x: -x[1])
    top = ", ".join(f"{s} ({n})" for s, n in gap_states[:3])
    recs.append(
        f"2. **CALM trailed NWS on {b.get('nws_only_hit',0)} confirmed events.** "
        f"Concentrated in {top}. Pull the predictions for those cell-hours and inspect feature inputs — "
        f"these are training-set candidates for the next retrain."
    )
if b.get("both_missed", 0) > 10:
    recs.append(
        f"3. **{b.get('both_missed',0)} tornadoes were missed by both CALM and NWS.** "
        f"These are the hardest cases — overnight, marginal CAPE, fast-moving QLCS spin-ups. "
        f"Worth a separate review pass to see whether radar features (vrot, couplets) were present "
        f"but un-flagged."
    )
if b.get("calm_only_hit", 0) > 0:
    recs.append(
        f"4. **{b.get('calm_only_hit',0)} CALM-only hit(s) this window.** Use as differentiation "
        f"marketing material — but {b.get('calm_only_fa',0)} false alarms is too noisy to claim a "
        f"net edge. Fix FAR before publishing 'beats NWS' claims."
    )

if not recs:
    recs.append("No high-priority issues; performance is roughly in line with NWS this window.")

for r in recs:
    lines.append(r)
    lines.append("")

report = "\n".join(lines)
out_path = f"Reports/nws-reconciliation-2026-04-27.md"
with open(out_path, "w", encoding="utf-8") as f:
    f.write(report)
print(out_path)
print()
print(verdict)
