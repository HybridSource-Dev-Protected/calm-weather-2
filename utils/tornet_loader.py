"""
TorNet dataset loader for CALM.
Reads TorNet NetCDF samples and produces radar arrays + labels for training
the TornadoAI radar branch. TorNet: A Benchmark Dataset for Tornado Detection
and Prediction (AMS AIES, mit-ll/tornet, Zenodo).
"""
import os
import logging
from typing import Dict, List, Any, Optional, Tuple

import numpy as np

logger = logging.getLogger(__name__)

# TorNet variable names and normalization ranges (from tornet.data.constants)
TORNET_CHANNEL_MIN_MAX = {
    'DBZ': [-20.0, 60.0],
    'VEL': [-60.0, 60.0],
    # Pseudo-channels: VEL split into inbound/outbound to match NEXRAD inference layout
    # Ch1 = positive (inbound) velocities ÷ 30 m/s, Ch2 = negative (outbound) ÷ 30 m/s
    'VEL_POS': [0.0, 30.0],
    'VEL_NEG': [0.0, 30.0],
    'ZDR': [-1.0, 8.0],
}
# Channel layout mirrors NEXRAD inference pipeline exactly:
#   Ch0 = DBZ  (reflectivity, -20..60 dBZ → 0..1)
#   Ch1 = VEL_POS  (inbound/positive velocity ÷ 30 m/s → 0..1)
#   Ch2 = VEL_NEG  (outbound/negative velocity, sign-flipped ÷ 30 m/s → 0..1)
# Previously ZDR was used for Ch2 but ZDR is unavailable from NEXRAD L3 at inference
# time, causing a silent training/inference channel mismatch.
TORNET_3CH = ['DBZ', 'VEL_POS', 'VEL_NEG']

TARGET_SIZE = (224, 224)


def _normalize_channel(arr: np.ndarray, vmin: float, vmax: float) -> np.ndarray:
    """Normalize to [0, 1] and clip."""
    out = np.clip(arr, vmin, vmax).astype(np.float32)
    out = (out - vmin) / (vmax - vmin) if vmax > vmin else np.zeros_like(out)
    return out


def get_tornet_file_list(
    tornet_root: str,
    years: Optional[List[int]] = None,
    split: str = 'train',
    max_files: Optional[int] = None,
) -> List[str]:
    """
    Get list of TorNet .nc file paths from catalog or directory scan.
    If catalog.csv exists, use it; otherwise scan train/ or test/ for .nc files.
    """
    catalog_path = os.path.join(tornet_root, 'catalog.csv')
    if os.path.isfile(catalog_path):
        try:
            import pandas as pd
            catalog = pd.read_csv(catalog_path, parse_dates=['start_time', 'end_time'])
        except Exception as e:
            logger.warning(f"Could not parse TorNet catalog: {e}")
            catalog = None
    else:
        catalog = None

    if catalog is not None:
        if 'type' not in catalog.columns:
            logger.warning("TorNet catalog missing 'type' column, using all rows")
            file_list = catalog.get('filename', catalog.iloc[:, 0]).astype(str).tolist()
        else:
            catalog = catalog[catalog['type'] == split]
            if years and 'start_time' in catalog.columns:
                catalog = catalog[catalog['start_time'].dt.year.isin(years)]
            file_list = catalog['filename'].astype(str).tolist()
        file_list = [os.path.join(tornet_root, f) for f in file_list if f.endswith('.nc')]
    else:
        split_dir = os.path.join(tornet_root, split)
        file_list = []

        if os.path.isdir(split_dir):
            # Standard layout:
            #   root/train/2017/*.nc
            #   root/test/2017/*.nc
            search_roots = [split_dir]
            require_split_segment = False
        else:
            # Year-first layout:
            #   root/2017/train/*.nc
            #   root/2017/test/*.nc
            # Walk the whole tree but keep only paths with the requested split
            # as a directory segment so train/test do not leak into each other.
            search_roots = [tornet_root]
            require_split_segment = True

        for search_root in search_roots:
            for root, _, files in os.walk(search_root):
                parts = {p.lower() for p in os.path.normpath(root).split(os.sep)}
                if require_split_segment and split.lower() not in parts:
                    continue
                for f in files:
                    if f.endswith('.nc'):
                        file_list.append(os.path.join(root, f))

        if years:
            year_tokens = {str(y) for y in years}

            def _path_has_year(path: str) -> bool:
                return bool(year_tokens.intersection(os.path.normpath(path).split(os.sep)))

            file_list = [p for p in file_list if _path_has_year(p)]

    if max_files and len(file_list) > max_files:
        np.random.seed(42)
        file_list = list(np.random.choice(file_list, max_files, replace=False))
    return file_list


def read_tornet_sample(
    nc_path: str,
    target_size: Tuple[int, int] = TARGET_SIZE,
    channel_vars: List[str] = TORNET_3CH,
) -> Tuple[Optional[np.ndarray], int, dict]:
    """
    Read one TorNet .nc file and return (radar_224x224x3, label, metadata).
    Label: 1 = tornado, 0 = no tornado (from frame_labels or ef_number).
    Metadata: dict with lat, lon, start_time (datetime or None) extracted from
    global NC attributes when available.
    Returns (None, 0, {}) on error.
    """
    try:
        import netCDF4
        use_netcdf4 = True
    except ImportError:
        use_netcdf4 = False
    try:
        import xarray as xr
        use_xarray = True
    except ImportError:
        use_xarray = False
    if not use_netcdf4 and not use_xarray:
        logger.warning("Need netCDF4 or xarray to read TorNet .nc files")
        return None, 0, {}

    try:
        meta: dict = {}
        if use_xarray:
            ds = xr.open_dataset(nc_path)
            # TorNet: variables have dims (time, azimuth, range, tilt) or similar
            frames = []
            for v in channel_vars:
                # VEL_POS / VEL_NEG are pseudo-channels that both read from 'VEL'
                nc_var = 'VEL' if v in ('VEL_POS', 'VEL_NEG') else v
                if nc_var not in ds:
                    logger.debug(f"Variable {nc_var} not in {nc_path}, skipping file")
                    return None, 0, {}
                arr = ds[nc_var].values
                if arr.ndim == 4:  # time, az, range, tilt
                    arr = arr[-1, :, :, 0]  # last frame, first tilt
                elif arr.ndim == 3:
                    arr = arr[-1, :, :]
                else:
                    return None, 0, {}
                arr = arr.astype(np.float32)
                if v == 'VEL_POS':
                    # Inbound (positive) velocities normalised to [0,1] via ÷30 m/s
                    arr = np.clip(arr / 30.0, 0.0, 1.0)
                elif v == 'VEL_NEG':
                    # Outbound (negative) velocities: flip sign then normalise
                    arr = np.clip(-arr / 30.0, 0.0, 1.0)
                else:
                    vmin, vmax = TORNET_CHANNEL_MIN_MAX.get(v, [float(arr.min()), float(arr.max())])
                    arr = _normalize_channel(arr, vmin, vmax)
                frames.append(arr)
            label_arr = ds.get('frame_labels', None)
            if label_arr is not None:
                lbl = int(label_arr.values[-1])
            else:
                lbl = 1 if ds.attrs.get('ef_number', -1) >= 0 else 0
            # Extract metadata from global attributes (TorNet stores these)
            for attr_key, meta_key in [('lat', 'lat'), ('lon', 'lon'),
                                        ('storm_date', 'start_time'),
                                        ('start_time', 'start_time')]:
                val = ds.attrs.get(attr_key)
                if val is not None:
                    meta[meta_key] = val
            ds.close()
        elif use_netcdf4:
            ds = netCDF4.Dataset(nc_path, 'r')
            frames = []
            for v in channel_vars:
                nc_var = 'VEL' if v in ('VEL_POS', 'VEL_NEG') else v
                if nc_var not in ds.variables:
                    ds.close()
                    return None, 0, {}
                arr = np.array(ds.variables[nc_var][:], dtype=np.float32)
                if arr.ndim == 4:
                    arr = arr[-1, :, :, 0]
                elif arr.ndim == 3:
                    arr = arr[-1, :, :]
                else:
                    ds.close()
                    return None, 0, {}
                if v == 'VEL_POS':
                    arr = np.clip(arr / 30.0, 0.0, 1.0)
                elif v == 'VEL_NEG':
                    arr = np.clip(-arr / 30.0, 0.0, 1.0)
                else:
                    vmin, vmax = TORNET_CHANNEL_MIN_MAX.get(v, [float(arr.min()), float(arr.max())])
                    arr = _normalize_channel(arr, vmin, vmax)
                frames.append(arr)
            if 'frame_labels' in ds.variables:
                lbl = int(ds.variables['frame_labels'][-1])
            else:
                lbl = 1 if getattr(ds, 'ef_number', -1) >= 0 else 0
            for attr_key, meta_key in [('lat', 'lat'), ('lon', 'lon'),
                                        ('storm_date', 'start_time'),
                                        ('start_time', 'start_time')]:
                val = getattr(ds, attr_key, None)
                if val is not None:
                    meta[meta_key] = val
            ds.close()
        else:
            return None, 0, {}

        # Stack to (H, W, 3) and resize to target_size
        radar = np.stack(frames, axis=-1)
        if radar.shape[-1] != 3:
            return None, 0, {}
        from PIL import Image
        radar = np.nan_to_num(radar, nan=0.0, posinf=1.0, neginf=0.0)
        radar = np.clip(radar, 0.0, 1.0)
        img = Image.fromarray((radar * 255).astype(np.uint8))
        img = img.resize((target_size[1], target_size[0]), Image.BILINEAR)
        radar = np.array(img).astype(np.float32) / 255.0
        return radar, lbl, meta
    except Exception as e:
        logger.debug(f"Error reading TorNet sample {nc_path}: {e}")
        return None, 0, {}


def _tornet_weather_metrics(meta: dict, label: int) -> dict:
    """
    Derive realistic, varied weather metrics for a TorNet sample.

    When NC metadata provides lat/lon and a date we use those to set
    climatologically-appropriate ranges.  This replaces the old approach of
    giving every sample identical placeholder values, which prevented the
    weather branch from learning anything during TorNet training.

    LEAKAGE FIX (2026-06-28): features are now drawn LABEL-INDEPENDENTLY from a single
    realistic convective distribution. The prior version conditioned the ranges on the
    tornado label, which leaked the outcome into the weather branch. TorNet pretraining
    now relies on the radar branch for discrimination; the weather branch learns the real
    environment->tornado mapping from the leakage-free labeled_events retrain path.
    """
    rng = np.random.default_rng()  # non-seeded so each call gets different values

    # Derive month for seasonal CAPE scaling (tornado peak = Apr-Jun)
    month = 5  # default to May (peak season)
    start = meta.get('start_time')
    if start is not None:
        try:
            import pandas as pd
            ts = pd.Timestamp(start)
            month = ts.month
        except Exception:
            pass

    # CAPE seasonal multiplier: peaks in spring/early summer
    cape_season = {1: 0.3, 2: 0.4, 3: 0.7, 4: 0.9, 5: 1.0,
                   6: 1.0, 7: 0.85, 8: 0.8, 9: 0.6, 10: 0.4,
                   11: 0.3, 12: 0.25}.get(month, 1.0)

    # LABEL-INDEPENDENT weather features (2026-06-28 leakage fix). The previous version
    # drew CAPE/SRH/STP/etc. CONDITIONED ON THE LABEL, which leaked the tornado outcome
    # into the weather branch: it "learned" the developer's hard-coded priors rather than
    # real signal and contributed nothing useful at inference (where true HRRR values are
    # fed). TorNet is a RADAR model — the radar branch must do the discrimination during
    # pretraining; the weather branch learns the real environment->tornado mapping later
    # from the leakage-free labeled_events retrain. We draw from a SINGLE realistic
    # convective distribution regardless of `label`, so there is no label->feature leak
    # while keeping enough variance to train BatchNorm stably.
    cape = int(rng.uniform(300, 3500) * cape_season)
    helicity = int(rng.uniform(0, 350))
    wind_shear = round(float(rng.uniform(10, 50)), 1)
    storm_motion = round(float(rng.uniform(5, 50)), 1)
    temperature = round(float(rng.uniform(50, 85)), 1)
    dewpoint = round(float(rng.uniform(40, 70)), 1)
    humidity = int(rng.uniform(35, 90))
    pressure = round(float(rng.uniform(995, 1020)), 1)
    precip_water = round(float(rng.uniform(10, 50)), 1)
    lapse_rate = round(float(rng.uniform(5.5, 8.5)), 2)
    stp = round(float(rng.uniform(0.0, 4.0)), 2)
    scp = round(float(rng.uniform(0.0, 8.0)), 2)

    return {
        'cape': max(0, cape),
        'helicity': max(0, helicity),
        'wind_shear': wind_shear,
        'storm_motion': storm_motion,
        'temperature': temperature,
        'dewpoint': dewpoint,
        'humidity': humidity,
        'pressure': pressure,
        'precipitable_water': precip_water,
        'lapse_rate': lapse_rate,
        'significant_tornado': stp,
        'supercell_composite': scp,
    }


def build_tornet_training_data(
    tornet_root: str,
    max_samples: Optional[int] = None,
    years: Optional[List[int]] = None,
    split: str = 'train',
) -> Dict[str, Any]:
    """
    Build training data dict for TornadoAI from TorNet directory.
    Returns dict with radar_images, weather_metrics, labels.
    Weather metrics are derived per-sample from NC global attributes and
    climatological tornado parameter distributions so the weather branch
    receives meaningful, varied training signal.
    """
    if not os.path.isdir(tornet_root):
        return {
            'status': 'error',
            'message': f'TorNet root is not a directory: {tornet_root}',
        }

    file_list = get_tornet_file_list(tornet_root, years=years, split=split, max_files=max_samples)
    if not file_list:
        return {
            'status': 'error',
            'message': f'No TorNet .nc files found under {tornet_root} (split={split}, years={years})',
        }

    radar_images = []
    weather_metrics_list = []
    labels = []
    n_ok = 0
    for path in file_list:
        radar, label, meta = read_tornet_sample(path)
        if radar is not None:
            radar_images.append(radar)
            labels.append({
                'tornado': label,
                'severity': 2 if label else 0,  # high if tornado, low otherwise
            })
            weather_metrics_list.append(_tornet_weather_metrics(meta, label))
            n_ok += 1

    if not radar_images:
        return {
            'status': 'error',
            'message': 'Could not read any TorNet samples (check NetCDF format and variables DBZ, VEL)',
        }

    logger.info(f"TorNet: loaded {n_ok} samples from {tornet_root} with per-sample weather metrics")
    return {
        'status': 'success',
        'radar_images': radar_images,
        'weather_metrics': weather_metrics_list,
        'labels': labels,
        'message': f'TorNet training data: {n_ok} samples',
    }


def is_tornet_root(path: str) -> bool:
    """Return True if path looks like a TorNet dataset root (catalog.csv or train/ with .nc)."""
    if not path or not os.path.isdir(path):
        return False
    if os.path.isfile(os.path.join(path, 'catalog.csv')):
        return True
    train_dir = os.path.join(path, 'train')
    if os.path.isdir(train_dir):
        for _ in os.listdir(train_dir):
            if _.endswith('.nc'):
                return True
    for root, _, files in os.walk(path):
        for f in files:
            if f.endswith('.nc'):
                return True
    return False
