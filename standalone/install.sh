#!/usr/bin/env bash
# Install media-manager and the launcher stack on a plain Debian/Ubuntu host,
# without the Nivuus installer. Wraps hooks/install.py (the same install hook
# the installer runs), then starts the stack and harvests the API keys.
#
#   sudo ./standalone/install.sh [options]      (see --help)
#
# Docker Engine with the compose v2 plugin is a prerequisite and is NEVER
# installed here: https://docs.docker.com/engine/install/
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST=/opt/nivuus/media-manager
MEDIA_ROOT=/media/data
TRANSCODE_DIR=
TIMEZONE=
PROFILES=launcher
SEERR_BIND=0.0.0.0
MAINTAINERR_BIND=0.0.0.0
APOLLO_URL=
MUSIC_DIR=
NO_START=0

usage() {
  cat <<USAGE
Usage: install.sh [options]
  --media-root DIR       library root, holds Downloads, Movies, TV Shows (default $MEDIA_ROOT)
  --transcode-dir DIR    Plex transcode directory (default MEDIA_ROOT/.transcode)
  --timezone TZ          e.g. Europe/Paris (default: this host's)
  --jellyfin             also run Jellyfin (profile jellyfin)
  --home-assistant       also run Home Assistant (profile home-assistant, port 8123)
  --music-dir DIR        music library for Music Assistant (read-only)
  --apollo-url URL       list an external Apollo/Sunshine in the discovery JSON
  --seerr-bind ADDR      address Seerr listens on (default $SEERR_BIND, i.e. the LAN)
  --maintainerr-bind ADDR address Maintainerr listens on (default $MAINTAINERR_BIND, i.e. the LAN)
  --no-start             install and configure only, do not start the stack
USAGE
}

while [ $# -gt 0 ]; do
  case "$1" in
    --media-root) MEDIA_ROOT="${2:?}"; shift 2 ;;
    --transcode-dir) TRANSCODE_DIR="${2:?}"; shift 2 ;;
    --timezone) TIMEZONE="${2:?}"; shift 2 ;;
    --jellyfin) PROFILES="$PROFILES,jellyfin"; shift ;;
    --home-assistant) PROFILES="$PROFILES,home-assistant"; shift ;;
    --music-dir) MUSIC_DIR="${2:?}"; shift 2 ;;
    --apollo-url) APOLLO_URL="${2:?}"; shift 2 ;;
    --seerr-bind) SEERR_BIND="${2:?}"; shift 2 ;;
    --maintainerr-bind) MAINTAINERR_BIND="${2:?}"; shift 2 ;;
    --no-start) NO_START=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo): the install hook writes under /opt and sets ownership" >&2; exit 1; }

# --- Prerequisites: checked, never installed -------------------------------
if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
  echo "Docker Engine with the compose v2 plugin is required and was not found." >&2
  echo "Install it from the official instructions, then run this again:" >&2
  echo "  https://docs.docker.com/engine/install/" >&2
  exit 1
fi
for tool in python3 git; do
  command -v "$tool" >/dev/null 2>&1 || { echo "missing prerequisite: $tool (apt install $tool)" >&2; exit 1; }
done
if [ -z "$TIMEZONE" ]; then
  TIMEZONE="$(timedatectl show -p Timezone --value 2>/dev/null || true)"
  TIMEZONE="${TIMEZONE:-UTC}"
fi
[ -n "$TRANSCODE_DIR" ] || TRANSCODE_DIR="${MEDIA_ROOT%/}/.transcode"

# --- 1. The install hook, as the installer runs it --------------------------
# The hook creates the data directories with the stack user's ownership
# (PUID/PGID 1000, see hooks/install.py) and renders the .env.
answers="$(python3 - "$MEDIA_ROOT" "$TRANSCODE_DIR" "$TIMEZONE" <<'PY'
import json, sys
media, transcode, tz = sys.argv[1:4]
print(json.dumps({"package": {}, "hw": {}, "answers": {
    "media_root": media, "transcode_dir": transcode, "timezone": tz}}))
PY
)"
printf '%s' "$answers" | python3 "$REPO/hooks/install.py" --phase install --root /

# --- 2. Library directories: owned by the stack user, or the *arr cannot write
PUID="$(sed -n 's/^PUID=//p' "$DEST/.env" | tail -n1)"
PGID="$(sed -n 's/^PGID=//p' "$DEST/.env" | tail -n1)"
mkdir -p "$MEDIA_ROOT/Downloads" "$MEDIA_ROOT/Movies" "$MEDIA_ROOT/TV Shows" "$TRANSCODE_DIR"
chown "$PUID:$PGID" "$MEDIA_ROOT" "$MEDIA_ROOT/Downloads" "$MEDIA_ROOT/Movies" "$MEDIA_ROOT/TV Shows" "$TRANSCODE_DIR"
# Seerr runs as uid 1000 and keeps its SQLite database here.
mkdir -p "$DEST/overseerr"
chown 1000:1000 "$DEST/overseerr"

# --- 3. Launcher settings in the .env (only where still empty) --------------
set_args=(--set "SEERR_BIND=$SEERR_BIND" --set "MAINTAINERR_BIND=$MAINTAINERR_BIND")
[ -z "$APOLLO_URL" ] || set_args+=(--set "APOLLO_URL=$APOLLO_URL")
[ -z "$MUSIC_DIR" ] || { mkdir -p "$MUSIC_DIR"; set_args+=(--set "MUSIC_DIR=$MUSIC_DIR"); }
python3 "$REPO/standalone/standalone.py" configure --env "$DEST/.env" --profiles "$PROFILES" "${set_args[@]}"

if [ "$NO_START" -eq 1 ]; then
  echo "Installed in $DEST. Start it with: cd $DEST && docker compose up -d"
  exit 0
fi

# --- 4. Start, harvest the keys, start the rest -----------------------------
cd "$DEST"
# The services that write the keys come first; Recyclarr and Lingarr read
# them when their container is created, so the full `up` comes after.
docker compose up -d radarr sonarr prowlarr seerr
python3 "$REPO/standalone/standalone.py" harvest --env "$DEST/.env" --deploy "$DEST"
docker compose up -d
# Tautulli writes its key once started, so it is harvested after the full up.
python3 "$REPO/standalone/standalone.py" harvest --env "$DEST/.env" --deploy "$DEST" \
  --require TAUTULLI_API_KEY --timeout 180 --interval 5
cat <<WARN

WARNING: Maintainerr (port 6246) has NO authentication: anyone who can reach it
can delete media. It listens on $MAINTAINERR_BIND. Restrict it with a firewall to
your LAN (e.g. ufw allow from 192.168.0.0/16 to any port 6246 proto tcp), or
re-run with --maintainerr-bind 127.0.0.1.
WARN
echo "Done. Services: (cd $DEST && docker compose ps) ; discovery: http://$(hostname -I | awk '{print $1}'):8098/.well-known/nivuus.json"
