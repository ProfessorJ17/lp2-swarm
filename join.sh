#!/usr/bin/env bash
# LP2 swarm — one-line join (Linux/macOS).
# Usage:  curl -sL <this-url> | bash -s -- <server-url> [name] [email]
set -e
SERVER="${1:?usage: join.sh <coordinator-url> [solver-name] [email]}"
NAME="${2:-}"
EMAIL="${3:-}"
if [ -z "$NAME" ]; then
  if [ -r /dev/tty ]; then read -r -p "solver name (public leaderboard): " NAME < /dev/tty || true; fi
  NAME="${NAME:-$(hostname)}"
fi
if [ -z "$EMAIL" ] && [ -r /dev/tty ]; then
  read -r -p "email (optional, must be unique, blank to skip): " EMAIL < /dev/tty || true
fi
EXTRA=""
[ -n "$EMAIL" ] && EXTRA="--email $EMAIL"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
echo "[*] LP2 swarm worker — coordinator: $SERVER  name: $NAME"
curl -fsSL "https://raw.githubusercontent.com/ProfessorJ17/lp2-swarm/main/worker.py" -o "$TMP/worker.py"
exec python3 "$TMP/worker.py" --server "$SERVER" --name "$NAME" $EXTRA
