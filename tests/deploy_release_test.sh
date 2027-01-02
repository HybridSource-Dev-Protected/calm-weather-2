#!/usr/bin/env bash
# Tests scripts/deploy_release.sh with a throwaway repo and a stand-in for docker.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
export GIT_CONFIG_GLOBAL=/dev/null CALM_REPO="$T/live" CALM_BACKUP_DIR="$T/bk" CALM_DEPLOY_TRIES=2 CALM_DEPLOY_PAUSE=0
export T PATH="$T/bin:$PATH"
mkdir "$T/bin"
cat > "$T/bin/docker" <<'D'
#!/usr/bin/env bash
echo "$*" >> "$T/calls"
v="$(cat "$T/live/version.txt")"
case "$*" in
  *scan_lock*) cat "$T/lock" ;;
  inspect*) if [ "$v" = "$(cat "$T/bad")" ]; then echo unhealthy; else echo healthy; fi ;;
  *curl*) echo "{\"status\":\"ok\",\"version\":\"$v\"}" ;;
esac
D
chmod +x "$T/bin/docker"
git init -q -b main "$T/src"; cd "$T/src"
rel() { echo "$1" > version.txt; echo "$1" > "${2:-app.py}"; git add -A; git commit -qm "$1"; git tag "v$1"; }
rel 1.0.0; git clone -q "$T/src" "$T/live"
python3 -c "import sqlite3;c=sqlite3.connect('$T/live/tornado_predictions.db');c.execute('create table x(a)');c.commit()"
echo '*.db' >> "$T/live/.git/info/exclude"
echo 0 > "$T/lock"; echo none > "$T/bad"
run() { : > "$T/calls"; set +e; out="$("$HERE/scripts/deploy_release.sh" "$@" 2>&1)"; rc=$?; set -e; }
live() { cat "$T/live/version.txt"; }
ok() { if ! eval "$2"; then echo "FAIL: $1"; echo "$out"; cat "$T/calls"; exit 1; fi; echo "ok: $1"; }

run;                 ok "nothing to do when current" '[ $rc = 0 ] && [ ! -s "$T/calls" ]'
rel 1.1.0; run --check; ok "check changes nothing" '[ $rc = 0 ] && [ "$(live)" = 1.0.0 ] && [ ! -s "$T/calls" ]'
run;                 ok "code change restarts" '[ $rc = 0 ] && [ "$(live)" = 1.1.0 ] && grep -q ^restart "$T/calls" && ! grep -q compose "$T/calls"'
                     ok "database is backed up" 'ls "$T"/bk/pre-deploy-v1.1.0-*.db >/dev/null'
rel 1.2.0 requirements.lock; run; ok "dependency change rebuilds" '[ $rc = 0 ] && grep -q "compose up -d --build" "$T/calls"'
rel 1.10.0; echo 1.10.0 > "$T/bad"; run; ok "bad release goes back" '[ $rc = 1 ] && [ "$(live)" = 1.2.0 ] && [[ "$out" == *"went back to v1.2.0"* ]]'
echo none > "$T/bad"; echo 1 > "$T/lock"; run; ok "waits for a scan" '[ $rc = 1 ] && [ "$(live)" = 1.2.0 ] && ! grep -q restart "$T/calls"'
echo 0 > "$T/lock"; echo x >> "$T/live/app.py"; run; ok "refuses uncommitted changes" '[ $rc = 1 ] && [ "$(live)" = 1.2.0 ]'
git -C "$T/live" checkout -q app.py; run; ok "picks 1.10 over 1.2" '[ $rc = 0 ] && [ "$(live)" = 1.10.0 ]'
run v1.1.0;          ok "named older release goes back" '[ $rc = 0 ] && [ "$(live)" = 1.1.0 ]'
echo y > "$T/live/new.py"; git -C "$T/live" add -A; git -C "$T/live" commit -qm local; run; ok "keeps unreleased live work" '[ $rc = 1 ] && [ -e "$T/live/new.py" ]'
git switch -qc side; rel 9.0.0; run v9.0.0; ok "refuses a tag that is not on main" '[ $rc = 1 ]'
run --bogus;         ok "refuses unknown options" '[ $rc = 1 ]'
