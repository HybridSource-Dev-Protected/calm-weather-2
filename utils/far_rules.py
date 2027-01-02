"""False-alarm reduction rules (2026-08-08).

Night conditional demotion — the v1 rule from the FAR deep-dive
(reports/false_alarms/2026-08-08_151500.md, scripts/backtest_cin_diurnal.py):
CALM's dominant false-alarm cohort is overnight elevated convection in the
Plains (high CAPE/SCP, stable boundary layer) that the feature vector cannot
see.  Hard time-of-day gates were rejected — 42/145 hit rows in the 90-day
backtest are overnight — but *within* the night subset helicity separates
(hit median 387 m2/s2 vs false-alarm median 291).  CIN was tested and killed:
its apparent separation was a diurnal-cycle proxy and it INVERTS at night.

Rule (90-day backtest of this exact form: 138/145 hit rows keep their tier,
false-alarm rows -18%, alert-tier FAR 0.951 -> 0.931): an ML moderate/high
prediction is DEMOTED to low — never suppressed; it stays on the map with a
"conditional" note — when ALL of:
  - overnight (UTC hour outside 13-23, matching the backtest bucketing)
  - helicity below threshold (default 350 m2/s2)
  - no NWS-warning linkage
  - no direct radar evidence (vrot override / persistent rotation)
  - no storm-scale corroboration from NOAA ProbSevere (ProbTor below keep
    threshold, default 3%; None passes the gate — absence of data must not
    protect a row, absence of a *storm object* is itself the signal the
    backtest measured)

Kill switch: CALM_NIGHT_DEMOTION_DISABLED=true.
Tunables: CALM_NIGHT_DEMOTION_HELICITY (350), CALM_NIGHT_DEMOTION_PROBTOR_KEEP (3).
"""
import os

# UTC hours treated as "day" — 13-23z. Matches the backtest bucketing; roughly
# 8 AM - 6 PM CDT. Deliberately not env-tunable: changing it invalidates the
# backtest evidence behind the rule.
DAY_HOURS_UTC = range(13, 24)

DEMOTABLE_TIERS = ('moderate', 'high')


def night_conditional_demotion(risk_level, utc_hour, helicity, *,
                               nws_linked=False, vrot_override=False,
                               persistent_rotation=False, probtor=None):
    """Return the demoted tier ('low') or None to leave the prediction alone.

    Pure decision function — callers apply the result and record the original
    tier (pre_demotion_risk) so live performance of the rule stays auditable.
    """
    if os.getenv('CALM_NIGHT_DEMOTION_DISABLED', 'false').strip().lower() in ('1', 'true', 'yes'):
        return None
    if (risk_level or '').lower() not in DEMOTABLE_TIERS:
        return None
    if utc_hour in DAY_HOURS_UTC:
        return None
    if nws_linked or vrot_override or persistent_rotation:
        return None
    try:
        hel_threshold = float(os.getenv('CALM_NIGHT_DEMOTION_HELICITY', '350'))
        probtor_keep = float(os.getenv('CALM_NIGHT_DEMOTION_PROBTOR_KEEP', '3'))
    except ValueError:
        hel_threshold, probtor_keep = 350.0, 3.0
    if (helicity or 0) >= hel_threshold:
        return None
    if probtor is not None and probtor >= probtor_keep:
        return None
    return 'low'


DEMOTION_NOTE = (
    "Conditional overnight pattern — risk tier reduced: elevated-storm signature "
    "(overnight, helicity below tornadic threshold, no NWS warning, no storm-scale "
    "radar corroboration). Monitoring continues; tier restores automatically if "
    "rotation, a warning, or ProbTor support appears on a later scan."
)
