#!/usr/bin/env python3
"""Snapshot the parts of a live CALM instance that git does not carry.

The repo holds the code. It deliberately does NOT hold the three things that make
this box *your running instance* — and losing them is unrecoverable in a way that
losing code is not:

    tornado_predictions.db   ~71 MB   predictions, labeled_events, couplet_observations,
                                      nws_lead_backup_240. Every skill number CALM
                                      reports is derived from this. Cannot be re-derived.
    models/saved/           ~375 MB   the trained weights currently in production —
                                      the specific ones the verified POD/FAR describe.
    .env                      tiny    secrets. Never belongs in git, still required to boot.

Explicitly NOT backed up: data/ (~96 GB of HRRR/NEXRAD download cache). It is
regenerable and would inflate a 450 MB job into a 96 GB one for zero recovery value.

The database is snapshotted through sqlite3's online backup API, not copied. CALM
runs the DB in WAL mode with a scanner writing every 5 minutes; a plain file copy
of a live WAL database can land mid-transaction and restore corrupt. The snapshot
is integrity-checked before it is packed.

Output is a single AES-256 encrypted archive plus a plaintext manifest (sizes,
SHA-256, git HEAD) so you can tell which commit the data belongs to.

Like rollback_model.py this never imports app.py — it has to work when the stack
is down, which is exactly when you need it.

Usage:
    # passphrase is read from the environment, never a flag (flags leak to `ps`)
    export CALM_BACKUP_PASSPHRASE='...'        # PowerShell: $env:CALM_BACKUP_PASSPHRASE='...'

    python scripts/backup_calm.py                       # -> backups/calm-<UTCstamp>.tar.gz.enc
    python scripts/backup_calm.py --out-dir D:/calm-backups
    python scripts/backup_calm.py --dry-run             # show payload + sizes, write nothing
    python scripts/backup_calm.py --upload 'rclone copy {archive} b2:calm-backups/'

    # unpack an archive into a staging dir (never writes over a live instance)
    python scripts/backup_calm.py --restore backups/calm-20260907T140000Z.tar.gz.enc

--upload runs one shell command after a successful backup, with {archive} and
{manifest} substituted. That is the whole offsite story: point it at rclone, aws
s3 cp, scp, whatever you settle on. Nothing else in this script cares where the
bytes end up.

See docs/DISASTER-RECOVERY.md for the full rebuild runbook.
"""
import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(ROOT, 'tornado_predictions.db')
ENV_PATH = os.path.join(ROOT, '.env')
MODELS_DIR = os.path.join(ROOT, 'models', 'saved')
DEFAULT_OUT = os.path.join(ROOT, 'backups')

PASSPHRASE_VAR = 'CALM_BACKUP_PASSPHRASE'
# aes-256-cbc + pbkdf2 is what the openssl shipped with Git for Windows supports
# everywhere; -pbkdf2 matters, the legacy KDF is weak against offline cracking.
OPENSSL_ARGS = ('-aes-256-cbc', '-salt', '-pbkdf2', '-iter', '200000')


def _human(n):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return f'{n:.1f} {unit}' if unit != 'B' else f'{n} B'
        n /= 1024


def _sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _dir_size(path):
    total = 0
    for dirpath, _, names in os.walk(path):
        for n in names:
            try:
                total += os.path.getsize(os.path.join(dirpath, n))
            except OSError:
                pass
    return total


def _git_head():
    """Which commit does this data belong to? Best-effort — never fatal."""
    try:
        out = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT,
                             capture_output=True, text=True, timeout=10)
        if out.returncode == 0:
            return out.stdout.strip()
    except Exception:
        pass
    return 'unknown'


def _require_openssl():
    path = shutil.which('openssl')
    if not path:
        sys.exit('ERROR: openssl not found on PATH.\n'
                 '       Git for Windows ships one at '
                 'C:/Program Files/Git/mingw64/bin/openssl.exe - add it to PATH.')
    return path


def _passphrase():
    pw = os.environ.get(PASSPHRASE_VAR)
    if not pw:
        sys.exit(f'ERROR: ${PASSPHRASE_VAR} is not set.\n'
                 f'       The archive holds .env, so it is always encrypted.\n'
                 f'       Store this passphrase somewhere OTHER than this machine:\n'
                 f'       a passphrase that dies with the box protects nothing.')
    if len(pw) < 12:
        sys.exit(f'ERROR: ${PASSPHRASE_VAR} is under 12 characters. Use a longer one.')
    return pw


def snapshot_db(dest):
    """Copy the live DB via sqlite3's online backup API, then verify it.

    Safe to run while the scanner is writing — that is the entire point of using
    the backup API over shutil.copy for a WAL-mode database.
    """
    src = sqlite3.connect(f'file:{DB_PATH}?mode=ro', uri=True)
    try:
        out = sqlite3.connect(dest)
        try:
            src.backup(out)
        finally:
            out.close()
    finally:
        src.close()

    check = sqlite3.connect(f'file:{dest}?mode=ro', uri=True)
    try:
        result = check.execute('PRAGMA integrity_check').fetchone()[0]
        tables = check.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
    finally:
        check.close()

    if result != 'ok':
        raise RuntimeError(f'snapshot failed integrity_check: {result}')
    return tables


def do_backup(args):
    missing = [p for p in (DB_PATH, ENV_PATH, MODELS_DIR) if not os.path.exists(p)]
    if missing:
        print('WARNING: not present, will be skipped:')
        for m in missing:
            print(f'  - {os.path.relpath(m, ROOT)}')

    db_size = os.path.getsize(DB_PATH) if os.path.exists(DB_PATH) else 0
    models_size = _dir_size(MODELS_DIR) if os.path.isdir(MODELS_DIR) else 0
    env_size = os.path.getsize(ENV_PATH) if os.path.exists(ENV_PATH) else 0

    print('Payload:')
    print(f'  tornado_predictions.db   {_human(db_size)}')
    print(f'  models/saved/            {_human(models_size)}')
    print(f'  .env                     {_human(env_size)}')
    print(f'  ---')
    print(f'  total (pre-compression)  {_human(db_size + models_size + env_size)}')
    print(f'  data/ cache              EXCLUDED (regenerable)')

    if args.dry_run:
        print('\n--dry-run: nothing written.')
        return 0

    # Deferred until here so --dry-run works without a passphrase or openssl.
    openssl = _require_openssl()
    passphrase = _passphrase()

    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    archive = os.path.join(out_dir, f'calm-{stamp}.tar.gz.enc')
    manifest_path = os.path.join(out_dir, f'calm-{stamp}.manifest.json')

    staging = tempfile.mkdtemp(prefix='calm-backup-')
    tarball = os.path.join(staging, 'payload.tar.gz')
    try:
        contents = {}

        if os.path.exists(DB_PATH):
            print('\nSnapshotting database (online backup API)...')
            snap = os.path.join(staging, 'tornado_predictions.db')
            tables = snapshot_db(snap)
            print(f'  integrity_check ok, {tables} tables, {_human(os.path.getsize(snap))}')
            contents['tornado_predictions.db'] = {
                'bytes': os.path.getsize(snap), 'tables': tables}

        if os.path.exists(ENV_PATH):
            shutil.copy2(ENV_PATH, os.path.join(staging, 'env'))
            contents['env'] = {'bytes': env_size}

        print('Packing...')
        with tarfile.open(tarball, 'w:gz') as tf:
            for name in ('tornado_predictions.db', 'env'):
                p = os.path.join(staging, name)
                if os.path.exists(p):
                    tf.add(p, arcname=name)
            if os.path.isdir(MODELS_DIR):
                tf.add(MODELS_DIR, arcname='models_saved')
                contents['models_saved'] = {'bytes': models_size}
        print(f'  tarball {_human(os.path.getsize(tarball))}')

        print('Encrypting (aes-256-cbc, pbkdf2)...')
        env = dict(os.environ)
        env['CALM_BK_PW'] = passphrase
        # -pass env: keeps the passphrase out of argv, which is world-readable via ps.
        proc = subprocess.run(
            [openssl, 'enc', *OPENSSL_ARGS, '-in', tarball, '-out', archive,
             '-pass', 'env:CALM_BK_PW'],
            env=env, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f'openssl failed: {proc.stderr.strip()}')

        digest = _sha256(archive)
        manifest = {
            'created_utc': datetime.now(timezone.utc).isoformat(),
            'git_head': _git_head(),
            'archive': os.path.basename(archive),
            'archive_bytes': os.path.getsize(archive),
            'archive_sha256': digest,
            'encryption': 'openssl aes-256-cbc -pbkdf2 -iter 200000',
            'contents': contents,
            'excluded': ['data/ (regenerable HRRR/NEXRAD cache)'],
        }
        with open(manifest_path, 'w', encoding='utf-8') as fh:
            json.dump(manifest, fh, indent=2)

        print(f'\nArchive   {archive}')
        print(f'Size      {_human(manifest["archive_bytes"])}')
        print(f'SHA-256   {digest}')
        print(f'Manifest  {manifest_path}')
        print(f'Git HEAD  {manifest["git_head"][:12]}')

        if args.upload:
            cmd = args.upload.format(archive=archive, manifest=manifest_path)
            print(f'\nUploading: {cmd}')
            up = subprocess.run(cmd, shell=True)
            if up.returncode != 0:
                print(f'WARNING: upload command exited {up.returncode}. '
                      f'The local archive is still valid at {archive}')
                return 1
            print('Upload OK.')
        else:
            print('\nNo --upload configured: this archive is still on the machine '
                  'it protects. Get it off the box.')
        return 0
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def do_restore(args):
    """Decrypt and unpack into a staging dir. Never writes over a live instance."""
    openssl = _require_openssl()
    passphrase = _passphrase()

    archive = os.path.abspath(args.restore)
    if not os.path.exists(archive):
        sys.exit(f'ERROR: no such archive: {archive}')

    dest = os.path.abspath(args.dest or (archive.rsplit('.tar.gz.enc', 1)[0] + '-restored'))
    if os.path.exists(dest) and os.listdir(dest):
        sys.exit(f'ERROR: {dest} exists and is not empty. Move it or pass --dest.')
    os.makedirs(dest, exist_ok=True)

    manifest_path = archive.rsplit('.tar.gz.enc', 1)[0] + '.manifest.json'
    if os.path.exists(manifest_path):
        with open(manifest_path, encoding='utf-8') as fh:
            manifest = json.load(fh)
        expected = manifest.get('archive_sha256')
        if expected:
            print('Verifying SHA-256...')
            actual = _sha256(archive)
            if actual != expected:
                sys.exit(f'ERROR: checksum mismatch.\n  expected {expected}\n  actual   {actual}\n'
                         '  The archive is corrupt or truncated. Do not use it.')
            print('  ok')
        print(f'  archive built from git {manifest.get("git_head", "?")[:12]} '
              f'at {manifest.get("created_utc", "?")}')

    tarball = os.path.join(dest, 'payload.tar.gz')
    print('Decrypting...')
    env = dict(os.environ)
    env['CALM_BK_PW'] = passphrase
    proc = subprocess.run(
        [openssl, 'enc', '-d', *OPENSSL_ARGS, '-in', archive, '-out', tarball,
         '-pass', 'env:CALM_BK_PW'],
        env=env, capture_output=True, text=True)
    if proc.returncode != 0:
        os.remove(tarball) if os.path.exists(tarball) else None
        sys.exit(f'ERROR: decrypt failed (wrong passphrase?): {proc.stderr.strip()}')

    print('Unpacking...')
    with tarfile.open(tarball, 'r:gz') as tf:
        tf.extractall(dest)
    os.remove(tarball)

    print(f'\nRestored to {dest}')
    print('Nothing live was touched. To put it into service, stop the stack and:')
    print(f'  cp {os.path.join(dest, "tornado_predictions.db")}  <repo>/tornado_predictions.db')
    print(f'  cp {os.path.join(dest, "env")}                     <repo>/.env')
    print(f'  cp -r {os.path.join(dest, "models_saved")}/*       <repo>/models/saved/')
    print('See docs/DISASTER-RECOVERY.md for the full rebuild order.')
    return 0


def main():
    ap = argparse.ArgumentParser(
        description='Back up the CALM state that git does not carry.')
    ap.add_argument('--out-dir', default=DEFAULT_OUT,
                    help=f'where to write the archive (default: {os.path.relpath(DEFAULT_OUT, ROOT)}/)')
    ap.add_argument('--dry-run', action='store_true',
                    help='show the payload and its size, write nothing')
    ap.add_argument('--upload', metavar='CMD',
                    help='shell command run after success; {archive} and {manifest} are substituted')
    ap.add_argument('--restore', metavar='ARCHIVE',
                    help='decrypt+unpack an archive into a staging dir (never overwrites a live instance)')
    ap.add_argument('--dest', help='staging dir for --restore')
    args = ap.parse_args()

    if args.restore:
        return do_restore(args)
    return do_backup(args)


if __name__ == '__main__':
    sys.exit(main())
