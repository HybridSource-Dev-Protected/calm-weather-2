"""County outlines for radar images, read from disk once.

MetPy's USCOUNTIES opens its four map files again for every image and never
closes them. On a busy storm day that used up the process's open files, and
the app could no longer reach the weather service.
"""
import threading

_lock = threading.Lock()
_counties = None


def us_counties():
    """Return the 1:20m county outlines as a feature for ax.add_feature()."""
    global _counties
    with _lock:
        if _counties is None:
            import cartopy.io.shapereader as shapereader
            from cartopy.feature import ShapelyFeature
            from metpy.cbook import get_test_data
            from metpy.plots import USCOUNTIES

            for ext in ('.cpg', '.dbf', '.prj', '.shx'):
                get_test_data('us_counties_20m' + ext, as_file_obj=False)
            reader = shapereader.Reader(get_test_data('us_counties_20m.shp', as_file_obj=False))
            try:
                shapes = tuple(reader.geometries())
            finally:
                reader.close()
            _counties = ShapelyFeature(shapes, USCOUNTIES.crs,
                                       facecolor='None', edgecolor='black')
        return _counties
