"""Tests for the night conditional demotion rule (utils/far_rules.py).

The rule ships with 90-day backtest evidence (scripts/backtest_cin_diurnal.py):
demote overnight moderate/high ML predictions with helicity < 350, no NWS
linkage, and no radar/ProbTor corroboration. These tests pin the exact
decision boundary so a refactor cannot silently widen the rule into the
nocturnal-hit population it was tuned to protect.
"""
import pytest

from utils.far_rules import night_conditional_demotion, DAY_HOURS_UTC


NIGHT_HOUR = 6    # 06z — 1 AM CDT, heart of the FA cohort
DAY_HOUR = 21     # 21z — 4 PM CDT, peak hit hour


def demote(**kw):
    args = dict(risk_level='moderate', utc_hour=NIGHT_HOUR, helicity=200)
    args.update(kw)
    return night_conditional_demotion(
        args.pop('risk_level'), args.pop('utc_hour'), args.pop('helicity'), **args)


def test_core_fa_archetype_demotes():
    # Overnight moderate, weak helicity, nothing corroborating -> low
    assert demote() == 'low'
    assert demote(risk_level='high') == 'low'


def test_daytime_never_demotes():
    assert demote(utc_hour=DAY_HOUR) is None
    for h in DAY_HOURS_UTC:
        assert demote(utc_hour=h) is None


def test_night_hours_are_00_to_12z():
    for h in list(range(0, 13)):
        assert demote(utc_hour=h) == 'low'


def test_helicity_at_or_above_350_keeps_tier():
    assert demote(helicity=350) is None
    assert demote(helicity=500) is None
    assert demote(helicity=349) == 'low'


def test_nws_linkage_keeps_tier():
    assert demote(nws_linked=True) is None


def test_radar_evidence_keeps_tier():
    assert demote(vrot_override=True) is None
    assert demote(persistent_rotation=True) is None


def test_probtor_keeps_tier_only_when_present_and_high():
    assert demote(probtor=3) is None
    assert demote(probtor=50) is None
    assert demote(probtor=2) == 'low'
    # Absence of a ProbSevere object is part of the FA signal — must NOT protect
    assert demote(probtor=None) == 'low'


def test_only_moderate_and_high_are_demotable():
    assert demote(risk_level='low') is None
    assert demote(risk_level='extreme') is None
    assert demote(risk_level='') is None
    assert demote(risk_level=None) is None


def test_none_helicity_treated_as_zero():
    assert demote(helicity=None) == 'low'


def test_kill_switch(monkeypatch):
    monkeypatch.setenv('CALM_NIGHT_DEMOTION_DISABLED', 'true')
    assert demote() is None


def test_helicity_threshold_env_tunable(monkeypatch):
    monkeypatch.setenv('CALM_NIGHT_DEMOTION_HELICITY', '250')
    assert demote(helicity=280) is None
    assert demote(helicity=240) == 'low'
