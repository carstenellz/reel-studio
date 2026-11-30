#!/bin/bash
# One-time setup for Reel Studio. Everything lives in
# ~/Library/Application Support/Reel Studio — delete that folder to uninstall.
set -uo pipefail

WANT="${1:-dev}"
APP="$(cd "$(dirname "$0")" && pwd)"
SUPPORT="$HOME/Library/Application Support/Reel Studio"
PAGE="$SUPPORT/setup.html"
LOG="$SUPPORT/setup.log"
BIN="$SUPPORT/bin"
mkdir -p "$SUPPORT" "$BIN"
echo $$ > "$SUPPORT/.installing"
export REELSTUDIO_HOME="$SUPPORT"
export UV_PYTHON_INSTALL_DIR="$SUPPORT/python"
export UV_CACHE_DIR="$SUPPORT/cache"
export UV_NO_PROGRESS=1
# Always use Reel Studio's own Python, never one already on the Mac (an Intel Homebrew Python
# would make everything run slowly under Rosetta on Apple Silicon).
export UV_PYTHON_PREFERENCE=only-managed
export UV_PYTHON_DOWNLOADS=automatic
export HF_HUB_DISABLE_TELEMETRY=1

STEPS=("Downloading the Python runtime" "Installing the video and speech tools" "Downloading the speech model (about 480 MB)" "Starting Reel Studio")

page() {  # page <current step index> [error message] [redirect url] [what to do next]
  local cur="$1" err="${2:-}" url="${3:-}" hint="${4:-Check your internet connection, then open Reel Studio again to retry.}"
  local refresh='<meta http-equiv="refresh" content="2">'
  [ -n "$url" ] && refresh="<meta http-equiv=\"refresh\" content=\"0;url=$url\">"
  [ -n "$err" ] && refresh=""
  local tail_html
  # (tr, not sed, for the carriage returns: macOS sed doesn't understand \r)
  tail_html="$(tail -c 6000 "$LOG" 2>/dev/null | tr '\r' '\n' | grep -v '^[[:space:]]*$' | tail -n 5 | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g')"
  {
    echo "<!doctype html><html><head><meta charset=utf-8>$refresh<title>Setting up Reel Studio</title>"
    cat <<'CSS'
<style>
body{margin:0;background:#F5F1FA;color:#21172F;font:16px/1.5 -apple-system,system-ui,sans-serif;display:grid;place-items:center;min-height:100vh}
.card{background:#fff;border-radius:22px;padding:36px 40px;max-width:520px;width:calc(100% - 32px);box-sizing:border-box}
h1{font-size:26px;letter-spacing:-.02em;margin:0 0 6px} p{color:#776B88;margin:0 0 22px}
ol{list-style:none;padding:0;margin:0} li{padding:9px 0 9px 34px;position:relative;color:#9b90ab}
li::before{content:"";position:absolute;left:0;top:11px;width:18px;height:18px;border-radius:50%;border:2px solid #E5DDEF;box-sizing:border-box}
li.done{color:#21172F} li.done::before{background:#21172F;border-color:#21172F}
li.now{color:#21172F;font-weight:600} li.now::before{border-color:#21172F;border-top-color:#FFE14D;animation:s 1s linear infinite}
@keyframes s{to{transform:rotate(360deg)}}
pre{background:#F5F1FA;border-radius:10px;padding:10px 12px;font-size:12px;color:#776B88;white-space:pre-wrap;word-break:break-all;margin:20px 0 0;max-height:120px;overflow:hidden}
.err{background:#FBE9E7;color:#8A1C14;border-radius:12px;padding:14px 16px;margin-top:18px}
</style></head><body><div class="card">
CSS
    if [ -n "$url" ]; then
      echo "<h1>Reel Studio is ready</h1><p>Opening it now. If nothing happens, <a href=\"$url\" style=\"color:#21172F;font-weight:700\">click here to open Reel Studio</a>.</p>"
    elif [ -n "$err" ]; then
      echo "<h1>Setup didn't finish</h1><p>Nothing was changed outside Reel Studio's own folder.</p>"
    else
      echo "<h1>Setting up Reel Studio</h1><p>This happens once and takes a few minutes, depending on your internet. You can leave this page open; the app opens here when it's ready.</p>"
    fi
    echo "<ol>"
    local i=0
    for s in "${STEPS[@]}"; do
      local cls=""
      if [ "$i" -lt "$cur" ]; then cls="done"; elif [ "$i" -eq "$cur" ] && [ -z "$err" ]; then cls="now"; fi
      echo "<li class=\"$cls\">$s</li>"
      i=$((i+1))
    done
    echo "</ol>"
    if [ -n "$err" ]; then
      echo "<div class=\"err\">$err<br><br>$hint Details are saved in ~/Library/Application Support/Reel Studio/setup.log</div>"
    fi
    echo "<pre>$tail_html</pre></div></body></html>"
  } > "$PAGE.tmp" && mv "$PAGE.tmp" "$PAGE"
}

fail() {  # fail <step> <message> [what to do next]
  page "$1" "$2" "" "${3:-}"
  rm -f "$SUPPORT/.installing"
  osascript -e 'display notification "Setup didn'"'"'t finish. Open Reel Studio again to retry." with title "Reel Studio"' >/dev/null 2>&1
  exit 1
}

echo "=== Reel Studio setup $(date) ($WANT) ==="
page 0
open "$PAGE"

# 1. uv (a self-contained Python manager) + Python 3.12, native to this Mac
# (sysctl tells the truth about Apple Silicon even if this script was started under Rosetta)
if [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = "1" ]; then
  ARCH="aarch64"; MACHINE="arm64"
else
  ARCH="x86_64"; MACHINE="x86_64"
fi
echo "Mac type: $ARCH (uname: $(uname -m))"
UV="$BIN/uv"
if [ "$(cat "$BIN/.arch" 2>/dev/null)" != "$ARCH" ]; then
  rm -f "$BIN/uv" "$BIN/uvx"  # left over from an earlier attempt for the wrong chip
fi
if [ ! -x "$UV" ]; then
  TRIPLE="$ARCH-apple-darwin"
  TMP="$(mktemp -d)"
  curl -fL --retry 3 -o "$TMP/uv.tar.gz" "https://github.com/astral-sh/uv/releases/latest/download/uv-$TRIPLE.tar.gz" \
    || fail 0 "Couldn't download the Python runtime."
  tar -xzf "$TMP/uv.tar.gz" -C "$BIN" --strip-components 1 || fail 0 "Couldn't unpack the Python runtime."
  rm -rf "$TMP"
  echo "$ARCH" > "$BIN/.arch"
fi
"$UV" venv --python "cpython-3.12-macos-$ARCH-none" --python-preference only-managed --clear "$SUPPORT/venv" \
  || fail 0 "Couldn't set up Python."
GOT="$("$SUPPORT/venv/bin/python" -c 'import platform; print(platform.machine())' 2>/dev/null)"
echo "Python: $("$SUPPORT/venv/bin/python" -c 'import sys; print(sys.executable, sys.version.split()[0])') ($GOT)"
if [ "$GOT" != "$MACHINE" ]; then
  fail 0 "Python came out for the wrong kind of Mac ($GOT instead of $MACHINE)." \
    "Quit Reel Studio, delete the folder ~/Library/Application Support/Reel Studio, then open Reel Studio again."
fi
page 1

# 2. packages
# --no-build: only ready-made packages, so uv picks versions built for this macOS instead of
# trying to compile one (which needs developer tools nobody has)
"$UV" pip install --no-build --python "$SUPPORT/venv/bin/python" -r "$APP/requirements.txt" \
  || fail 1 "Couldn't install the video and speech tools." \
    "Check your internet connection, then open Reel Studio again to retry. If it keeps happening, send the setup.log file to whoever gave you the app."
"$SUPPORT/venv/bin/python" -c "
import sys; sys.path.insert(0, sys.argv[1])
import engine; print('ffmpeg:', engine.ffmpeg()); engine.self_test(); print('video tools OK')
" "$APP" || fail 1 "The video tools were installed but a test edit didn't work." \
  "Open Reel Studio again to retry. If it happens again, send the setup.log file to whoever gave you the app."
page 2

# 3. speech model
# (a background ticker keeps the status page's log tail fresh while the model downloads)
( while sleep 3; do page 2; done ) &
TICKER=$!
"$SUPPORT/venv/bin/python" -c "
import sys; sys.path.insert(0, sys.argv[1])
import engine; engine.get_model('small.en'); print('model ready')
" "$APP"
MODEL_OK=$?
kill "$TICKER" 2>/dev/null
[ "$MODEL_OK" -eq 0 ] || fail 2 "Couldn't download the speech model."
page 3

# 4. done — start the app and send the setup page to it
echo "$WANT" > "$SUPPORT/.installed"
rm -rf "$SUPPORT/cache"
rm -f "$SUPPORT/port"
cd "$SUPPORT" && nohup "$SUPPORT/venv/bin/python" "$APP/../boot/boot.py" >> "$SUPPORT/server.log" 2>&1 &
for _ in $(seq 1 60); do
  sleep 0.5
  if [ -f "$SUPPORT/port" ]; then
    PORT="$(cat "$SUPPORT/port")"
    if curl -fs --max-time 2 "http://127.0.0.1:$PORT/api/ping" >/dev/null 2>&1; then
      page 4 "" "http://127.0.0.1:$PORT/"
      rm -f "$SUPPORT/.installing"
      echo "=== setup complete ==="
      exit 0
    fi
  fi
done
fail 3 "Reel Studio installed but didn't start."
