#!/usr/bin/env bash
# Put a GitHub release live on this machine.
#   deploy_release.sh             newest release; does nothing if it is already live
#   deploy_release.sh v1.2.0      that release, including an older one to go back
#   deploy_release.sh --check     say what would happen, change nothing
# Waits for the running scan, backs up the database, restarts (or rebuilds when
# the image changed), checks health and version, and goes back if that fails.
# The database is not rolled back; the backup path is printed.
set -euo pipefail
REPO="${CALM_REPO:-$(cd "$(dirname "$0")/.." && pwd)}"
BACKUPS="${CALM_BACKUP_DIR:-$HOME/calm-backups}"
APP=calm-tornado-prediction
WORKER=calm-prediction-worker
TRIES="${CALM_DEPLOY_TRIES:-60}"
PAUSE="${CALM_DEPLOY_PAUSE:-2}"

main() {
  local check=0 want='' tag old changed rebuild=0 version
  for a in "$@"; do case "$a" in --check) check=1 ;; v[0-9]*) want="$a" ;; *) die "unknown option $a" ;; esac; done
  cd "$REPO"
  exec 9>"$(git rev-parse --absolute-git-dir)/calm-deploy.lock"
  flock -n 9 || die "another deploy is running"

  git fetch -q origin main --tags
  tag="${want:-$(git tag -l 'v[0-9]*' --merged origin/main --sort=-v:refname | sed -n 1p)}"
  [ -n "$tag" ] || { say "no releases yet"; return 0; }
  git rev-parse -q --verify "refs/tags/$tag" >/dev/null || die "no release called $tag"
  git merge-base --is-ancestor "$tag" origin/main || die "$tag is not on main"
  old="$(git rev-parse HEAD)"
  [ "$(git rev-parse "$tag^{commit}")" != "$old" ] || { say "$tag is already live"; return 0; }
  [ -z "$(git status --porcelain)" ] || die "the live folder has uncommitted changes"
  # Naming a release is how you go back; the automatic choice only moves forward.
  if [ -z "$want" ] && ! git merge-base --is-ancestor HEAD "$tag"; then
    die "the live code has changes that are not in $tag; merge and release them, or name the release to use"
  fi
  changed="$(git diff --name-only HEAD "$tag")"
  if grep -qE '^(Dockerfile|\.dockerignore|requirements\.(txt|lock)|docker-compose[^/]*\.yml|nginx/|frontend/)' <<<"$changed"; then rebuild=1; fi
  say "$(git describe --tags --always HEAD) -> $tag, $([ $rebuild = 1 ] && echo rebuild || echo restart)"
  [ $check = 0 ] || return 0

  wait_for_scan
  backup "$tag"
  git checkout -q --detach "$tag"
  version="$(cat version.txt)"
  if start $rebuild && healthy "$version"; then say "$tag is live"; return 0; fi
  say "$tag did not come up healthy, going back"
  docker logs --tail 40 $APP 2>&1 || true
  git checkout -q --detach "$old"
  version="$(cat version.txt 2>/dev/null || true)"
  if start $rebuild && healthy "$version"; then die "went back to $(git describe --tags --always)"; fi
  die "the previous version is not healthy either; the site needs attention"
}

say() { echo "$(date -u +%FT%TZ) $*"; }
die() { say "ERROR: $*" >&2; exit 1; }

wait_for_scan() {
  local n
  for _ in $(seq 1 "$TRIES"); do
    n="$(docker exec calm-redis redis-cli exists calm:scan_lock)" || die "cannot reach redis"
    [ "$n" != 0 ] || return 0
    sleep "$PAUSE"
  done
  die "a scan is still running; try again shortly"
}

backup() {
  local db="${CALM_DB:-$REPO/tornado_predictions.db}" out
  mkdir -p "$BACKUPS"
  out="$BACKUPS/pre-deploy-$1-$(date -u +%Y%m%dT%H%M%SZ).db"
  (umask 077; python3 -I - "$db" "$out") <<'PY' || die "database backup failed"
import sqlite3, sys
src = sqlite3.connect(f'file:{sys.argv[1]}?mode=ro', uri=True)
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
sys.exit(dst.execute('PRAGMA integrity_check').fetchone()[0] != 'ok')
PY
  say "database backed up to $out"
  find "$BACKUPS" -maxdepth 1 -type f -name 'pre-deploy-v*.db' -printf '%T@ %p\n' \
    | sort -rn | tail -n +6 | cut -d' ' -f2- | while read -r f; do rm -f -- "$f"; done
}

start() {
  if [ "$1" = 1 ]; then docker compose up -d --build; else docker restart $APP $WORKER; fi
}

healthy() {   # healthy <version, or empty for code from before versions>
  local body
  for _ in $(seq 1 "$TRIES"); do
    if [ "$(docker inspect -f '{{.State.Health.Status}}' $APP 2>/dev/null)" = healthy ] \
       && body="$(docker exec $APP curl -fsS -m 10 http://localhost:5000/health 2>/dev/null)" \
       && { [ -z "$1" ] || grep -qF "\"version\":\"$1\"" <<<"$body"; }; then return 0; fi
    sleep "$PAUSE"
  done
  return 1
}

main "$@"; exit
