"""Train a PyTorch TorNet radar branch and export it to ONNX.

This is intended for newer NVIDIA GPUs where TensorFlow wheels do not yet
support the device architecture, but PyTorch does.

Example:
    python scripts/train_tornet_branch_onnx.py \
      --data-root /mnt/d/TorNet \
      --output-prefix models/saved/tornet_radar \
      --max-samples 50000 \
      --epochs 20 \
      --batch-size 64

Outputs:
    <output-prefix>_branch.onnx
    <output-prefix>_branch.pt
    <output-prefix>_meta.json
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import torch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from utils.tornet_loader import get_tornet_file_list, read_tornet_sample  # noqa: E402


def _parse_years(raw: str | None) -> list[int] | None:
    if not raw:
        return None
    return [int(part.strip()) for part in raw.split(",") if part.strip()]


def _seed_everything(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    try:
        import torch

        torch.manual_seed(seed)
        torch.cuda.manual_seed_all(seed)
    except Exception:
        pass


class TorNetDataset:
    def __init__(self, files: list[str], augment: bool = False):
        self.files = list(files)
        self.augment = augment

    def __len__(self) -> int:
        return len(self.files)

    def __getitem__(self, idx: int):
        import torch

        radar, label, _ = read_tornet_sample(self.files[idx], target_size=(120, 120))
        if radar is None:
            # Keep the loader robust if one file is malformed.
            radar = np.zeros((120, 120, 3), dtype=np.float32)
            label = 0

        x = radar[:, :, :2].astype(np.float32)  # DBZ + signed/positive velocity proxy
        if self.augment:
            if random.random() < 0.5:
                x = np.flip(x, axis=0).copy()
            if random.random() < 0.5:
                x = np.flip(x, axis=1).copy()
            if random.random() < 0.2:
                noise = np.random.normal(0.0, 0.015, size=x.shape).astype(np.float32)
                x = np.clip(x + noise, 0.0, 1.0)

        x = np.transpose(x, (2, 0, 1))  # C,H,W
        y = np.float32(1.0 if label else 0.0)
        return torch.from_numpy(x), torch.tensor(y)


class TorNetBranch(torch.nn.Module):
    def __init__(self, embed_dim: int = 128):
        super().__init__()
        import torch.nn as nn

        self.features = nn.Sequential(
            nn.Conv2d(2, 32, kernel_size=3, padding=1, bias=False),
            nn.BatchNorm2d(32),
            nn.SiLU(inplace=True),
            nn.MaxPool2d(2),
            nn.Conv2d(32, 64, kernel_size=3, padding=1, bias=False),
            nn.BatchNorm2d(64),
            nn.SiLU(inplace=True),
            nn.MaxPool2d(2),
            nn.Conv2d(64, 128, kernel_size=3, padding=1, bias=False),
            nn.BatchNorm2d(128),
            nn.SiLU(inplace=True),
            nn.MaxPool2d(2),
            nn.Conv2d(128, 192, kernel_size=3, padding=1, bias=False),
            nn.BatchNorm2d(192),
            nn.SiLU(inplace=True),
            nn.AdaptiveAvgPool2d((1, 1)),
        )
        self.embed = nn.Sequential(
            nn.Flatten(),
            nn.Linear(192, embed_dim),
            nn.SiLU(inplace=True),
            nn.Dropout(0.2),
        )
        self.classifier = nn.Linear(embed_dim, 1)

    def forward(self, x):
        embedding = self.embed(self.features(x))
        logit = self.classifier(embedding).squeeze(1)
        return logit, embedding


def _metrics_from_logits(logits, labels) -> dict[str, float]:
    import torch

    probs = torch.sigmoid(logits).detach().float().cpu()
    y = labels.detach().float().cpu()
    pred = (probs >= 0.5).float()
    acc = (pred == y).float().mean().item()
    pos_rate = pred.mean().item()
    try:
        from sklearn.metrics import roc_auc_score

        auc = float(roc_auc_score(y.numpy(), probs.numpy())) if len(set(y.numpy().tolist())) > 1 else math.nan
    except Exception:
        auc = math.nan
    return {"accuracy": acc, "positive_rate": pos_rate, "auc": auc}


def _evaluate(model, loader, device, criterion) -> dict[str, float]:
    import torch

    model.eval()
    losses = []
    logits_all = []
    labels_all = []
    with torch.no_grad():
        for x, y in loader:
            x = x.to(device, non_blocking=True)
            y = y.to(device, non_blocking=True)
            logits, _ = model(x)
            loss = criterion(logits, y)
            losses.append(float(loss.item()))
            logits_all.append(logits.detach())
            labels_all.append(y.detach())
    logits = torch.cat(logits_all) if logits_all else torch.empty(0, device=device)
    labels = torch.cat(labels_all) if labels_all else torch.empty(0, device=device)
    metrics = _metrics_from_logits(logits, labels) if labels.numel() else {}
    metrics["loss"] = float(np.mean(losses)) if losses else math.nan
    return metrics


def _export_onnx(model, output_prefix: str, device: str) -> Path:
    import torch

    onnx_path = Path(f"{output_prefix}_branch.onnx")
    model.eval()
    dummy = torch.zeros(1, 2, 120, 120, device=device)
    torch.onnx.export(
        model,
        dummy,
        str(onnx_path),
        input_names=["radar"],
        output_names=["logit", "embedding"],
        dynamic_axes={"radar": {0: "batch"}, "logit": {0: "batch"}, "embedding": {0: "batch"}},
        opset_version=17,
    )
    return onnx_path


def _onnx_smoke(onnx_path: Path) -> dict[str, Any]:
    import onnxruntime as ort

    providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
    sess = ort.InferenceSession(str(onnx_path), providers=providers)
    x = np.zeros((1, 2, 120, 120), dtype=np.float32)
    x[:, 0, :, :] = 0.85
    x[:, 1, :, :] = 0.70
    logit, embedding = sess.run(None, {"radar": x})
    prob = 1.0 / (1.0 + np.exp(-float(np.asarray(logit).reshape(-1)[0])))
    emb = np.asarray(embedding)
    return {
        "providers": sess.get_providers(),
        "probability": prob,
        "embedding_shape": list(emb.shape),
        "embedding_finite": bool(np.isfinite(emb).all()),
        "probability_finite": bool(np.isfinite(prob)),
        "probability_range_ok": bool(0.0 <= prob <= 1.0),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Train TorNet PyTorch branch and export ONNX.")
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--output-prefix", default="models/saved/tornet_radar")
    parser.add_argument("--max-samples", type=int, default=50000)
    parser.add_argument("--years", default=None)
    parser.add_argument("--epochs", type=int, default=20)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--num-workers", type=int, default=8)
    parser.add_argument(
        "--class-scan-samples",
        type=int,
        default=2000,
        help="Number of training files to scan for class balance. 0 disables scan and uses --pos-weight.",
    )
    parser.add_argument(
        "--pos-weight",
        type=float,
        default=8.0,
        help="Fallback positive-class weight when class scanning is disabled.",
    )
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--val-frac", type=float, default=0.15)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()

    import torch
    from torch.utils.data import DataLoader, Subset
    from tqdm import tqdm

    _seed_everything(args.seed)
    output_prefix = str(Path(args.output_prefix))
    output_dir = Path(output_prefix).parent
    output_dir.mkdir(parents=True, exist_ok=True)
    for suffix in ("_branch.onnx", "_branch.pt", "_meta.json"):
        path = Path(f"{output_prefix}{suffix}")
        if path.exists() and not args.overwrite:
            raise SystemExit(f"Refusing to overwrite {path}; pass --overwrite or choose another prefix.")

    device = "cuda" if torch.cuda.is_available() else "cpu"
    print("torch=", torch.__version__, flush=True)
    print("cuda_available=", torch.cuda.is_available(), flush=True)
    if torch.cuda.is_available():
        print("gpu=", torch.cuda.get_device_name(0), "capability=", torch.cuda.get_device_capability(0), flush=True)
    print("device=", device, flush=True)

    files = get_tornet_file_list(
        args.data_root,
        years=_parse_years(args.years),
        split="train",
        max_files=args.max_samples,
    )
    if not files:
        raise SystemExit("No TorNet .nc files found. Check --data-root, --years, and train/test layout.")
    random.shuffle(files)
    n_val = max(1, int(len(files) * args.val_frac))
    val_files = files[:n_val]
    train_files = files[n_val:]
    print(f"files train={len(train_files)} val={len(val_files)}", flush=True)

    train_ds = TorNetDataset(train_files, augment=True)
    val_ds = TorNetDataset(val_files, augment=False)
    loader_kwargs = {
        "num_workers": args.num_workers,
        "pin_memory": device == "cuda",
    }
    if args.num_workers > 0:
        loader_kwargs.update({"persistent_workers": True, "prefetch_factor": 4})

    train_loader = DataLoader(
        train_ds,
        batch_size=args.batch_size,
        shuffle=True,
        **loader_kwargs,
    )
    val_loader = DataLoader(
        val_ds,
        batch_size=args.batch_size,
        shuffle=False,
        **loader_kwargs,
    )

    # Estimate class balance from a bounded subset. Reading every NetCDF just
    # to compute pos_weight can dominate runtime on WSL/Windows-mounted drives
    # and leave the GPU idle before training even starts.
    if args.class_scan_samples > 0:
        scan_n = min(args.class_scan_samples, len(train_ds))
        scan_indices = list(range(scan_n))
        scan_ds = Subset(train_ds, scan_indices)
        scan_loader = DataLoader(
            scan_ds,
            batch_size=args.batch_size,
            shuffle=False,
            **loader_kwargs,
        )
        y_count = torch.zeros(2)
        for _, y in tqdm(scan_loader, desc=f"class-scan {scan_n}"):
            y_count[1] += y.sum().cpu()
            y_count[0] += (1 - y).sum().cpu()
        pos = max(float(y_count[1]), 1.0)
        neg = max(float(y_count[0]), 1.0)
        weight_value = neg / pos
        print(
            f"class_counts_sampled neg={int(neg)} pos={int(pos)} "
            f"pos_weight={weight_value:.3f}",
            flush=True,
        )
    else:
        weight_value = args.pos_weight
        print(f"class_scan_disabled pos_weight={weight_value:.3f}", flush=True)
    pos_weight = torch.tensor([weight_value], device=device)

    model = TorNetBranch(embed_dim=128).to(device)
    criterion = torch.nn.BCEWithLogitsLoss(pos_weight=pos_weight)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=max(args.epochs, 1))

    best_auc = -1.0
    best_state = None
    history = []
    for epoch in range(1, args.epochs + 1):
        model.train()
        train_losses = []
        pbar = tqdm(train_loader, desc=f"epoch {epoch}/{args.epochs}")
        for x, y in pbar:
            x = x.to(device, non_blocking=True)
            y = y.to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            logits, _ = model(x)
            loss = criterion(logits, y)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            optimizer.step()
            train_losses.append(float(loss.item()))
            pbar.set_postfix(loss=f"{np.mean(train_losses):.4f}")
        scheduler.step()

        val = _evaluate(model, val_loader, device, criterion)
        train_loss = float(np.mean(train_losses)) if train_losses else math.nan
        row = {"epoch": epoch, "train_loss": train_loss, **{f"val_{k}": v for k, v in val.items()}}
        history.append(row)
        print("epoch_metrics=", json.dumps(row, default=str), flush=True)
        auc = val.get("auc", math.nan)
        score = auc if np.isfinite(auc) else val.get("accuracy", 0.0)
        if score > best_auc:
            best_auc = score
            best_state = {k: v.detach().cpu() for k, v in model.state_dict().items()}

    if best_state:
        model.load_state_dict(best_state)

    pt_path = Path(f"{output_prefix}_branch.pt")
    torch.save({"state_dict": model.state_dict(), "history": history, "args": vars(args)}, pt_path)
    onnx_path = _export_onnx(model, output_prefix, device)
    smoke = _onnx_smoke(onnx_path)
    if not smoke["embedding_finite"] or not smoke["probability_range_ok"]:
        raise SystemExit(f"ONNX smoke test failed: {smoke}")

    meta = {
        "trained_at_utc": datetime.now(timezone.utc).isoformat(),
        "framework": "pytorch",
        "artifact": str(onnx_path),
        "pt_artifact": str(pt_path),
        "input_shape": [120, 120, 2],
        "embed_dim": 128,
        "channels": ["DBZ", "VEL"],
        "dbz_mean": 18.0,
        "dbz_std": 25.0,
        "vel_mean": 0.0,
        "vel_std": 20.0,
        "train_files": len(train_files),
        "val_files": len(val_files),
        "best_score": best_auc,
        "history": history,
        "onnx_smoke": smoke,
    }
    meta_path = Path(f"{output_prefix}_meta.json")
    meta_path.write_text(json.dumps(meta, indent=2, default=str), encoding="utf-8")
    print("onnx_smoke=", json.dumps(smoke, indent=2, default=str), flush=True)
    print(f"DONE artifacts: {onnx_path} {pt_path} {meta_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
