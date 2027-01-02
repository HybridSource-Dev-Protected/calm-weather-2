#!/usr/bin/env bash
# Copy one encrypted backup (archive + manifest) to a NAS share, read it back to
# prove it arrived intact, then delete NAS copies past the retention period.
#   nas_copy.sh /path/to/calm-<stamp>.tar.gz.enc
# Settings (environment, or ~/.config/calm/nas.env):
#   CALM_NAS_HOST       host name or IP of the NAS
#   CALM_NAS_SHARE      share name, e.g. Public
#   CALM_NAS_DIR        folder inside the share (default CALM-Backups)
#   CALM_NAS_AUTH       optional smbclient credentials file; guest if unset
#   CALM_NAS_KEEP_DAYS  retention (default 30)
set -euo pipefail
ARCHIVE="$(realpath "$1")"
HERE="$(cd "$(dirname "$0")" && pwd)"
DIR="${CALM_NAS_DIR:-CALM-Backups}"
IMAGE=calm-nas-client
NAME="$(basename "$ARCHIVE")"
MANIFEST="${NAME%.tar.gz.enc}.manifest.json"
[[ "$NAME" =~ ^calm-[0-9]{8}T[0-9]{6}Z\.tar\.gz\.enc$ ]] || { echo "NAS ERROR: unexpected archive name $NAME"; exit 1; }

docker image inspect "$IMAGE" >/dev/null 2>&1 \
  || docker build -q -t "$IMAGE" - < "$HERE/nas-client.Dockerfile" >/dev/null
# Containers cannot resolve .local names, so look the address up here.
IP="$(getent ahostsv4 "$CALM_NAS_HOST" | awk 'NR==1{print $1}' || true)"
[ -n "$IP" ] || { echo "NAS ERROR: cannot find $CALM_NAS_HOST on the network"; exit 1; }

auth=(-U guest -N); mounts=(-v "$(dirname "$ARCHIVE"):/b:ro")
if [ -n "${CALM_NAS_AUTH:-}" ]; then auth=(-A /auth); mounts+=(-v "$CALM_NAS_AUTH:/auth:ro"); fi
smb() {  # smb <smbclient commands>
  timeout 1800 docker run --rm -i --user "$(id -u):$(id -g)" "${mounts[@]}" "$IMAGE" \
    smbclient "//$IP/$CALM_NAS_SHARE" "${auth[@]}" -t 120 -c "$1"
}

smb "mkdir \"$DIR\"" >/dev/null 2>&1 || true   # fails harmlessly if it exists
# Upload under a temporary name so a broken transfer never looks like a backup.
smb "cd \"$DIR\"; put \"/b/$NAME\" \"$NAME.part\"; put \"/b/$MANIFEST\" \"$MANIFEST\"" >/dev/null 2>&1 \
  || { echo "NAS ERROR: upload failed"; exit 1; }
want="$(sha256sum "$ARCHIVE" | cut -d' ' -f1)"
got="$(smb "cd \"$DIR\"; get \"$NAME.part\" -" 2>/dev/null | sha256sum | cut -d' ' -f1)"
[ "$want" = "$got" ] || { echo "NAS ERROR: the copy on the NAS does not match"; exit 1; }
smb "cd \"$DIR\"; del \"$NAME\"" >/dev/null 2>&1 || true   # re-run of the same backup
smb "cd \"$DIR\"; rename \"$NAME.part\" \"$NAME\"" >/dev/null 2>&1 || { echo "NAS ERROR: rename failed"; exit 1; }
listing="$(smb "cd \"$DIR\"; ls" 2>/dev/null)"
grep -qF " $NAME " <<<"$listing" || { echo "NAS ERROR: $NAME missing after upload"; exit 1; }
echo "NAS copy verified: $NAME -> $CALM_NAS_HOST/$CALM_NAS_SHARE/$DIR"

cutoff="$(date -u -d "-${CALM_NAS_KEEP_DAYS:-30} days" +%Y%m%dT%H%M%SZ)"
grep -oE 'calm-[0-9]{8}T[0-9]{6}Z\.(tar\.gz\.enc(\.part)?|manifest\.json)' <<<"$listing" | sort -u | while read -r f; do
  if [[ "${f:5:16}" < "$cutoff" ]]; then smb "cd \"$DIR\"; del \"$f\"" >/dev/null 2>&1 </dev/null; echo "NAS pruned $f"; fi
done
