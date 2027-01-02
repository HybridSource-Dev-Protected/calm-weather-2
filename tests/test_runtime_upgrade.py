"""Behaviour that changed silently between dependency versions."""
import asyncio
import queue

import numpy as np
import pytest

import app as calm


def _profile():
    levels = [(1000, 100, 24, 21, 5, 150), (925, 800, 20, 17, 12, 170), (850, 1500, 17, 12, 17, 190),
              (700, 3100, 8, -2, 22, 220), (600, 4400, 0, -12, 25, 235), (500, 5800, -11, -25, 30, 245),
              (400, 7500, -24, -40, 35, 250)]
    hourly = {"time": []}
    for p, z, t, td, spd, drc in levels:
        for key, val in (("geopotential_height", z), ("temperature", t), ("dew_point", td),
                         ("wind_speed", spd), ("wind_direction", drc)):
            hourly[f"{key}_{p}hPa"] = [val]
    return {"hourly": hourly}


@pytest.fixture(autouse=True)
def _first_hour(monkeypatch):
    monkeypatch.setattr(calm, "_open_meteo_current_hour_index", lambda _h: 0)


def test_supercell_composite_is_computed():
    out = calm._compute_supercell_composite_from_pl(_profile(), 2500)
    assert out is not None and np.isfinite(out["scp"]) and out["scp"] > 0


def test_stream_generator_releases_its_slot():
    import main

    async def run():
        q = queue.Queue()
        with calm._sse_lock:
            calm._sse_clients.append(q)
        gen = main._stream_events(q)
        assert "connected" in await gen.__anext__()
        q.put("event: x\n\n")
        assert await gen.__anext__() == "event: x\n\n"
        await gen.aclose()
        assert q not in calm._sse_clients

    asyncio.run(run())



SURFACE = {"hourly": {"temperature_2m": [77], "relative_humidity_2m": [85], "surface_pressure": [1000]}}
HRRR = {"cape": 3000, "sbcape": 2800, "srh_01km": 250, "srh_03km": 320, "shear_06km_knots": 50,
        "t2m_c": 26, "d2m_c": 22, "psfc_hpa": 1000}


def test_significant_tornado_is_computed():
    assert calm._compute_sig_tornado_from_pl(_profile(), SURFACE, 2500)["stp"] > 0


def test_hrrr_indices_match_the_published_formulas():
    # SCP = MUCAPE/1000 * SRH/50 * shear term (capped at 1)
    assert calm._compute_scp_from_hrrr(HRRR) == pytest.approx(3000 / 1000 * 320 / 50, rel=1e-3)
    # STP = SBCAPE/1500 * LCL term (1 below 1000 m) * SRH/150 * shear/20 m/s
    assert calm._compute_stp_from_hrrr(HRRR) == pytest.approx(
        2800 / 1500 * 250 / 150 * (50 / 1.94384) / 20, rel=1e-3)
