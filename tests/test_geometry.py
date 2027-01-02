from utils.geometry import geometry_centroid, point_in_polygon


def test_geometry_centroid_polygon():
    geom = {
        "type": "Polygon",
        "coordinates": [[
            [-100.0, 40.0],
            [-99.0, 40.0],
            [-99.0, 41.0],
            [-100.0, 41.0],
            [-100.0, 40.0],
        ]]
    }
    lat, lon = geometry_centroid(geom)
    assert round(lat, 3) == 40.5
    assert round(lon, 3) == -99.5


def test_point_in_polygon_true_false():
    geom = {
        "type": "Polygon",
        "coordinates": [[
            [-100.0, 40.0],
            [-99.0, 40.0],
            [-99.0, 41.0],
            [-100.0, 41.0],
            [-100.0, 40.0],
        ]]
    }
    assert point_in_polygon((-99.5, 40.5), geom) is True
    assert point_in_polygon((-98.0, 40.5), geom) is False
