#!/bin/bash
# Reel Studio launcher.
# First launch installs a private Python + the speech model into
# ~/Library/Application Support/Reel Studio (nothing system-wide), showing
# progress in the browser. After that it just starts the app.

RES="$(cd "$(dirname "$0")/../Resources" && pwd)"
APP="$RES/app"
SUPPORT="$HOME/Library/Application Support/Reel Studio"
mkdir -p "$SUPPORT"
export REELSTUDIO_HOME="$SUPPORT"
PY="$SUPPORT/venv/bin/python"
STAMP="$SUPPORT/.installed"
BOOT="$RES/boot/boot.py"
# setup re-runs only when the Python packages change, so app updates open straight away
WANT="$(cat "$APP/requirements.txt" "$APP/install.sh" | shasum | cut -c1-12)"

# Already running? Just bring it up (restarting it first if a newer version is on disk).
if [ -f "$SUPPORT/port" ]; then
  PORT="$(cat "$SUPPORT/port")"
  PING="$(curl -fs --max-time 2 "http://127.0.0.1:$PORT/api/ping" 2>/dev/null)"
  if echo "$PING" | grep -q reelstudio; then
    RUNNING="$(echo "$PING" | sed -n 's/.*"version": *"\([^"]*\)".*/\1/p')"
    if [ -x "$PY" ] && [ "$(cat "$STAMP" 2>/dev/null)" = "$WANT" ]; then
      if ! "$PY" "$BOOT" --newer-than "$RUNNING" 2>/dev/null; then
        open "http://127.0.0.1:$PORT/"
        exit 0
      fi
      CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 -X POST -H "X-Reel-Studio: 1" "http://127.0.0.1:$PORT/api/restart")"
      if [ "$CODE" = "200" ]; then
        # it restarts itself into the newer version on the same address
        sleep 3
        open "http://127.0.0.1:$PORT/"
        exit 0
      elif [ "$CODE" = "409" ]; then
        # busy editing: keep going, the update installs when it's done
        open "http://127.0.0.1:$PORT/"
        exit 0
      fi
    fi
    # an older copy that can't restart itself, or setup needs to run again: stop it
    curl -fs --max-time 3 -X POST -H "X-Reel-Studio: 1" "http://127.0.0.1:$PORT/api/quit" >/dev/null 2>&1
    sleep 1.5
  fi
fi

# Install in progress? Show its status page.
if [ -f "$SUPPORT/.installing" ] && kill -0 "$(cat "$SUPPORT/.installing")" 2>/dev/null; then
  open "$SUPPORT/setup.html"
  exit 0
fi

if [ -x "$PY" ] && [ "$(cat "$STAMP" 2>/dev/null)" = "$WANT" ]; then
  cd "$SUPPORT" && nohup "$PY" "$BOOT" --open >> "$SUPPORT/server.log" 2>&1 &
  exit 0
fi

nohup /bin/bash "$APP/install.sh" "$WANT" >> "$SUPPORT/setup.log" 2>&1 &
exit 0
