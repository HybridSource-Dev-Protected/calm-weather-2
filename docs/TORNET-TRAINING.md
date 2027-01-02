# Training the radar model with TorNet

CALM can train its radar branch on the **TorNet** dataset: full-resolution polarimetric NEXRAD data labeled with tornado events (see [AIES-D-24-0006.1](https://journals.ametsoc.org/view/journals/aies/4/1/AIES-D-24-0006.1.xml), [mit-ll/tornet](https://github.com/mit-ll/tornet)).

## Why TorNet

- **Real tornado labels**: Radar samples are tied to actual tornado reports (and non-tornado samples).
- **Polarimetric variables**: DBZ, VEL, ZDR, etc. in NetCDF format.
- **Benchmark**: Improves detection over operational baselines in published results.

Training on TorNet gives the model real “tornado vs no tornado” radar signal instead of ImageNet pretraining + mock data only.

## 1. Download TorNet

TorNet is hosted on Zenodo (one archive per year). You need at least the **catalog** and one or more year archives.

- Catalog + 2013 (3 GB): [Zenodo 12636522](https://doi.org/10.5281/zenodo.12636522)
- Other years (2014–2022): see [TorNet README](https://github.com/mit-ll/tornet#downloading-the-data).

After download, untar into a single directory. That directory should contain:

- `catalog.csv`
- `train/` (and optionally `test/`) with `.nc` files

Set this directory as **`TORNET_ROOT`** (e.g. in `.env` or your shell).

## 2. Train via API

With the app running and `TORNET_ROOT` set:

```bash
curl -X POST http://localhost:5000/api/model/train \
  -H "Content-Type: application/json" \
  -d '{
    "data_path": "/path/to/tornet",
    "tornet_max_samples": 5000,
    "tornet_years": [2018, 2019, 2020],
    "epochs": 15,
    "batch_size": 32,
    "validation_split": 0.2
  }'
```

Or omit `data_path` to use the `TORNET_ROOT` environment variable:

```bash
export TORNET_ROOT=/path/to/tornet
curl -X POST http://localhost:5000/api/model/train \
  -H "Content-Type: application/json" \
  -d '{"tornet_max_samples": 3000, "epochs": 10}'
```

**Parameters:**

| Parameter | Meaning |
|-----------|--------|
| `data_path` | TorNet root directory (or set `TORNET_ROOT`) |
| `tornet_max_samples` | Max number of .nc samples to load (default 5000) |
| `tornet_years` | Optional list of years, e.g. `[2018, 2019, 2020]` |
| `epochs`, `batch_size`, `validation_split` | Standard training args |

## 3. What gets trained

- **Radar branch**: ResNet50V2 head is trained on 224×224×3 images derived from TorNet (DBZ, VEL, ZDR normalized and resized).
- **Weather branch**: Receives dummy placeholders per sample (TorNet does not provide CAPE/helicity per frame).
- **Combined model**: Both branches run; the radar branch gets the real TorNet labels.

So the useful learned signal is in the **radar branch**. At inference, CALM still uses **RainViewer** imagery by default; there is a domain shift (TorNet = NEXRAD, inference = RainViewer). For best alignment, consider using NEXRAD-derived products at inference in the future.

## 4. Data format

The loader in `utils/tornet_loader.py` expects:

- **Catalog**: `catalog.csv` with columns including `filename`, `type` (train/test), and `start_time` (for year filter).
- **NetCDF**: Each `.nc` file has variables `DBZ`, `VEL`, `ZDR` (and optionally `frame_labels` or attribute `ef_number` for labels). Dimensions are (time, azimuth, range, tilt); the loader uses the last frame and first tilt.

If you have a different layout (e.g. files only in `train/` with no catalog), the loader will scan for `.nc` files under the root.

## 5. Optional: TorNet’s own model

TorNet provides a pretrained CNN and training scripts (Keras 3, multiple backends). To use their model directly you would:

- Install the [tornet](https://github.com/mit-ll/tornet) package and use their data loader and `train_tornado_keras.py`.
- Their input is multi-channel polarimetric arrays, not 224×224 RGB; so integrating their model into CALM would require a separate inference path (e.g. NEXRAD input and their weights).

CALM’s integration instead **uses TorNet data** to train CALM’s existing ResNet-based radar branch, so no change to the current inference pipeline is required.
