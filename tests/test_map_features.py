"""County outlines must not leave map files open for every radar image."""
import os

import pytest

pytest.importorskip("cartopy")
pytest.importorskip("metpy")

from utils import map_features


def _open_map_files():
    links = []
    for fd in os.listdir('/proc/self/fd'):
        try:
            links.append(os.readlink(f'/proc/self/fd/{fd}'))
        except OSError:
            pass
    return sum('us_counties' in link for link in links)


@pytest.mark.skipif(not os.path.isdir('/proc/self/fd'), reason='needs /proc')
def test_counties_are_read_once_and_their_files_closed(monkeypatch):
    import cartopy.io.shapereader as shapereader
    monkeypatch.setattr(map_features, '_counties', None)
    opened = []
    real = shapereader.Reader
    monkeypatch.setattr(shapereader, 'Reader', lambda *a, **k: opened.append(1) or real(*a, **k))
    try:
        first = map_features.us_counties()
    except Exception as e:   # MetPy downloads the map the first time
        pytest.skip(f'county map not available: {e}')
    assert map_features.us_counties() is first
    assert len(opened) == 1
    assert len(list(first.geometries())) > 3000
    assert _open_map_files() == 0
