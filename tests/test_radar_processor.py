import numpy as np

from utils.radar_processor import RadarProcessor


def test_process_radar_data_empty_returns_defaults():
    rp = RadarProcessor()
    results = rp.process_radar_data({"reflectivity": [], "velocity": []})
    assert results["mesocyclone"]["detected"] is False
    assert results["hook_echo"]["detected"] is False
    assert results["rotation_metrics"]["max_rotation"] == 0
