"""Train a CALM combined model from a TorNet dataset on a GPU workstation.

Example:
    python scripts/train_tornet_combined_gpu.py ^
      --data-root D:\tornet_merged ^
      --output-prefix models/saved/tornado_ai_gpu_new ^
      --max-samples 50000 ^
      --epochs 40 ^
      --batch-size 32

The script writes:
    <output-prefix>_combined.h5
    <output-prefix>_radar.h5
    <output-prefix>_weather.h5
    <output-prefix>_scaler.json
    <output-prefix>_train_manifest.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from models.tornado_ai import TornadoAI  # noqa: E402


def _parse_years(raw: str | None) -> list[int] | None:
    if not raw:
        return None
    years = []
    for part in raw.split(","):
        part = part.strip()
        if part:
            years.append(int(part))
    return years or None


def _artifact_paths(prefix: str) -> list[Path]:
    return [
        Path(f"{prefix}_combined.h5"),
        Path(f"{prefix}_radar.h5"),
        Path(f"{prefix}_weather.h5"),
        Path(f"{prefix}_scaler.json"),
        Path(f"{prefix}_meta.json"),
        Path(f"{prefix}_best.h5"),
    ]


def _fail_if_artifacts_exist(prefix: str, overwrite: bool) -> None:
    existing = [p for p in _artifact_paths(prefix) if p.exists()]
    if existing and not overwrite:
        joined = "\n  ".join(str(p) for p in existing)
        raise SystemExit(
            "Refusing to overwrite existing artifacts. Use --overwrite or choose "
            f"a new --output-prefix.\n  {joined}"
        )


def _smoke_test(prefix: str) -> dict:
    ai = TornadoAI(prefix)
    if not ai.is_model_trained() or ai.combined_model is None:
        return {"ok": False, "reason": "model did not reload as trained"}

    radar = np.random.default_rng(42).random((224, 224, 3), dtype=np.float32)
    weather = {
        "cape": 2500,
        "helicity": 250,
        "wind_shear": 40,
        "storm_motion": 30,
        "temperature": 75,
        "dewpoint": 65,
        "humidity": 70,
        "pressure": 1000,
        "precipitable_water": 35,
        "lapse_rate": 7,
        "significant_tornado": 3,
        "supercell_composite": 12,
    }
    pred = ai.predict(radar, weather)
    prob = pred.get("probability") if isinstance(pred, dict) else None
    ok = prob is not None and np.isfinite(float(prob)) and 0.0 <= float(prob) <= 1.0
    return {
        "ok": bool(ok),
        "probability": float(prob) if prob is not None else None,
        "prediction": pred,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Train CALM tornado_ai combined model from TorNet .nc files."
    )
    parser.add_argument("--data-root", required=True, help="TorNet root containing train/ or catalog.csv")
    parser.add_argument(
        "--output-prefix",
        default="models/saved/tornado_ai_gpu_new",
        help="Output prefix without suffix, e.g. models/saved/tornado_ai_gpu_new",
    )
    parser.add_argument("--max-samples", type=int, default=50000)
    parser.add_argument("--years", default=None, help="Comma-separated years, e.g. 2018,2019,2020")
    parser.add_argument("--epochs", type=int, default=40)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--validation-split", type=float, default=0.2)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()

    data_root = Path(args.data_root)
    if not data_root.exists():
        raise SystemExit(f"Data root not found: {data_root}")

    output_prefix = str(Path(args.output_prefix))
    output_dir = Path(output_prefix).parent
    output_dir.mkdir(parents=True, exist_ok=True)
    _fail_if_artifacts_exist(output_prefix, args.overwrite)

    years = _parse_years(args.years)

    print("=== CALM TorNet combined training ===", flush=True)
    print(f"data_root={data_root}", flush=True)
    print(f"output_prefix={output_prefix}", flush=True)
    print(f"max_samples={args.max_samples} years={years}", flush=True)
    print(f"epochs={args.epochs} batch_size={args.batch_size}", flush=True)

    try:
        import tensorflow as tf

        print(f"tensorflow={tf.__version__}", flush=True)
        print(f"gpus={tf.config.list_physical_devices('GPU')}", flush=True)
    except Exception as exc:
        print(f"tensorflow gpu check failed: {exc}", flush=True)

    ai = TornadoAI(output_prefix)
    training_data = ai.generate_training_data(
        str(data_root),
        tornet_max_samples=args.max_samples,
        tornet_years=years,
    )
    if training_data.get("status") != "success":
        raise SystemExit(f"Training data load failed: {training_data}")

    n = len(training_data.get("radar_images") or [])
    labels = training_data.get("labels") or []
    n_pos = sum(1 for item in labels if item.get("tornado"))
    print(f"loaded_samples={n} positives={n_pos} negatives={n - n_pos}", flush=True)

    result = ai.train(
        training_data,
        validation_split=args.validation_split,
        epochs=args.epochs,
        batch_size=args.batch_size,
    )
    print("training_result=", json.dumps(result, indent=2, default=str), flush=True)
    if result.get("status") != "success":
        raise SystemExit("Training failed or sanity guard blocked save.")

    smoke = _smoke_test(output_prefix)
    print("smoke_test=", json.dumps(smoke, indent=2, default=str), flush=True)
    if not smoke.get("ok"):
        raise SystemExit("Smoke test failed; do not deploy these artifacts.")

    manifest = {
        "trained_at_utc": datetime.now(timezone.utc).isoformat(),
        "data_root": str(data_root),
        "output_prefix": output_prefix,
        "max_samples": args.max_samples,
        "years": years,
        "epochs": args.epochs,
        "batch_size": args.batch_size,
        "validation_split": args.validation_split,
        "loaded_samples": n,
        "positive_samples": n_pos,
        "negative_samples": n - n_pos,
        "training_result": result,
        "smoke_test": smoke,
        "artifacts": [str(p) for p in _artifact_paths(output_prefix) if p.exists()],
    }
    manifest_path = Path(f"{output_prefix}_train_manifest.json")
    manifest_path.write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
    print(f"wrote_manifest={manifest_path}", flush=True)
    print("DONE. Send back the *_combined.h5, *_radar.h5, *_weather.h5, *_scaler.json, *_meta.json, and *_train_manifest.json files.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
