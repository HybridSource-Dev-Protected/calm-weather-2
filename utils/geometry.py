import threading as _threading

_land_geom = None
_land_lock = _threading.Lock()


def _get_land_geom():
    """Lazy-load and cache the Natural Earth 50m land MultiPolygon."""
    global _land_geom
    if _land_geom is not None:
        return _land_geom
    with _land_lock:
        if _land_geom is not None:
            return _land_geom
        try:
            import os
            import cartopy
            import cartopy.io.shapereader as shpreader
            from shapely.ops import unary_union
            # Point cartopy at the volume-mounted path so shapefiles survive restarts
            data_dir = os.environ.get('CARTOPY_DATA_DIR', '/app/data/cartopy')
            if os.path.isdir(data_dir):
                cartopy.config['data_dir'] = data_dir
            shp = shpreader.natural_earth(resolution='50m', category='physical', name='land')
            _land_geom = unary_union(list(shpreader.Reader(shp).geometries()))
        except Exception:
            _land_geom = None
    return _land_geom


def is_over_land(lat, lon):
    """Return True if (lat, lon) falls on land, False if over water.
    Falls back to True (permissive) if the land geometry cannot be loaded,
    so a shapereader failure never silently drops predictions.
    """
    try:
        import shapely.geometry as sgeom
        geom = _get_land_geom()
        if geom is None:
            return True
        return bool(geom.contains(sgeom.Point(lon, lat)))
    except Exception:
        return True


def iter_polygon_rings(geometry):
    """Yield exterior rings for Polygon or MultiPolygon geometries."""
    if not geometry or "type" not in geometry:
        return
    gtype = geometry.get("type")
    if gtype == "Polygon":
        coords = geometry.get("coordinates") or []
        if coords:
            yield coords[0]
    elif gtype == "MultiPolygon":
        polys = geometry.get("coordinates") or []
        for poly in polys:
            if poly:
                yield poly[0]
    elif gtype == "GeometryCollection":
        geoms = geometry.get("geometries") or []
        for geom in geoms:
            for ring in iter_polygon_rings(geom):
                yield ring


def geometry_centroid(geometry):
    """Compute a simple centroid for Polygon/MultiPolygon/GeometryCollection."""
    points = []
    for ring in iter_polygon_rings(geometry):
        if len(ring) > 1 and ring[0] == ring[-1]:
            ring = ring[:-1]
        for coord in ring:
            if len(coord) >= 2:
                points.append((float(coord[0]), float(coord[1])))
    if not points:
        return None, None
    lon = sum(p[0] for p in points) / len(points)
    lat = sum(p[1] for p in points) / len(points)
    return lat, lon


def point_in_polygon(point, geometry):
    """Check if a point is within a Polygon or MultiPolygon geometry."""
    try:
        x, y = point
        for coordinates in iter_polygon_rings(geometry):
            if not coordinates:
                continue
            inside = False
            j = len(coordinates) - 1
            for i in range(len(coordinates)):
                if ((coordinates[i][1] > y) != (coordinates[j][1] > y) and
                    x < (coordinates[j][0] - coordinates[i][0]) * (y - coordinates[i][1]) /
                    (coordinates[j][1] - coordinates[i][1]) + coordinates[i][0]):
                    inside = not inside
                j = i
            if inside:
                return True
    except Exception:
        return False
    return False
