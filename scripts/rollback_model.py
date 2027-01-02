#!/usr/bin/env python3
"""Roll the tornado_ai model back to a previous snapshot.

CALM snapshots the live model into models/saved/rollback_<UTCstamp>/ before every
retrain (see _snapshot_model_artifacts in app.py). This tool restores one of those
snapshots over the live artifacts — the manual "undo" when a retrain degraded the
model and you want the previous one back.

Usage:
    python scripts/rollback_model.py --list
    python scripts/rollback_model.py --latest          # restore most recent snapshot
    python scripts/rollback_model.py --snapshot rollback_20260507T133825Z
    python scripts/rollback_model.py --latest --dry-run

After restoring, restart the app (or the prediction worker) so the model reloads
from disk. This script intentionally does NOT import app.py, so it stays fast and
usable even when the stack is down.
"""
import argparse
import glob
import json
import os
import shutil
import sys

SAVED_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         'models', 'saved')
MODEL_PREFIX = 'tornado_ai'
# Mirror _MODEL_ARTIFACT_SUFFIXES in app.py.
ARTIFACT_SUFFIXES = (
    '_combined.h5', '_radar.h5', '_weather.h5',
    '_scaler.json', '_meta.json', '_temp_scaling.json', '_platt.json',
)


def list_snapshots():
    return sorted(d for d in glob.glob(os.path.join(SAVED_DIR, 'rollback_*'))
                  if os.path.isdir(d))


def _snapshot_val_acc(snap_dir):
    meta = os.path.join(snap_dir, f'{MODEL_PREFIX}_meta.json')
    if os.path.exists(meta):
        try:
            with open(meta) as f:
                return json.load(f).get('validation_accuracy')
        except Exception:
            return None
    return None


def cmd_list():
    snaps = list_snapshots()
    if not snaps:
        print(f"No snapshots found under {SAVED_DIR}")
        return 0
    print(f"Snapshots under {SAVED_DIR} (oldest first):\n")
    for d in snaps:
        name = os.path.basename(d)
        acc = _snapshot_val_acc(d)
        n = len([s for s in ARTIFACT_SUFFIXES
                 if os.path.exists(os.path.join(d, f'{MODEL_PREFIX}{s}'))])
        acc_str = f"val_acc={acc}%" if acc is not None else "val_acc=?"
        print(f"  {name}    {acc_str}    ({n} artifacts)")
    # Show the current live model's accuracy for comparison.
    live_meta = os.path.join(SAVED_DIR, f'{MODEL_PREFIX}_meta.json')
    if os.path.exists(live_meta):
        try:
            with open(live_meta) as f:
                print(f"\nLive model: val_acc={json.load(f).get('validation_accuracy')}%")
        except Exception:
            pass
    return 0


def restore(snap_dir, dry_run=False):
    if not os.path.isdir(snap_dir):
        print(f"ERROR: snapshot dir not found: {snap_dir}", file=sys.stderr)
        return 1
    # Only restore known model artifacts; never clobber other files that may sit in a
    # snapshot dir (e.g. a legacy training_history.json or labeled_events_dump.sql).
    allowed = {f"{MODEL_PREFIX}{suf}" for suf in ARTIFACT_SUFFIXES}
    all_files = [f for f in glob.glob(os.path.join(snap_dir, '*')) if os.path.isfile(f)]
    files = [f for f in all_files if os.path.basename(f) in allowed]
    skipped = [os.path.basename(f) for f in all_files if os.path.basename(f) not in allowed]
    if not files:
        print(f"ERROR: snapshot has no recognised model artifacts: {snap_dir}", file=sys.stderr)
        return 1
    print(f"{'[dry-run] would restore' if dry_run else 'Restoring'} "
          f"{len(files)} artifacts from {os.path.basename(snap_dir)}:")
    for src in files:
        dst = os.path.join(SAVED_DIR, os.path.basename(src))
        print(f"  {os.path.basename(src)} -> {dst}")
        if not dry_run:
            shutil.copy2(src, dst)
    if skipped:
        print(f"  (skipped {len(skipped)} non-artifact file(s): {', '.join(sorted(skipped))})")
    if dry_run:
        print("\n[dry-run] no files changed.")
    else:
        print("\nDone. Restart the app/worker so the model reloads from disk.")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description="Roll the tornado_ai model back to a snapshot.")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument('--list', action='store_true', help="List available snapshots and exit.")
    g.add_argument('--latest', action='store_true', help="Restore the most recent snapshot.")
    g.add_argument('--snapshot', metavar='NAME',
                   help="Restore a specific snapshot (dir name or full path).")
    p.add_argument('--dry-run', action='store_true',
                   help="Show what would be restored without copying.")
    args = p.parse_args(argv)

    if args.list:
        return cmd_list()

    if args.latest:
        snaps = list_snapshots()
        if not snaps:
            print(f"No snapshots found under {SAVED_DIR}", file=sys.stderr)
            return 1
        return restore(snaps[-1], dry_run=args.dry_run)

    # --snapshot: a bare name (no path separator) always resolves under SAVED_DIR;
    # an explicit path (absolute or containing a separator) is used verbatim. Deciding
    # on the presence of a separator — not os.path.isdir — avoids accidentally picking
    # up a same-named dir in the current working directory.
    snap = args.snapshot
    if not os.path.isabs(snap) and os.path.dirname(snap) == '':
        snap = os.path.join(SAVED_DIR, snap)
    return restore(snap, dry_run=args.dry_run)


if __name__ == '__main__':
    sys.exit(main())
