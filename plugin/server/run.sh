#!/bin/bash
# Start the Reel Studio MCP server with Reel Studio's own Python (installed by the app's first-time setup).
HERE="$(cd "$(dirname "$0")" && pwd)"
for PY in "$HOME/Library/Application Support/Reel Studio/venv/bin/python" /opt/homebrew/bin/python3 /usr/local/bin/python3; do
  if [ -x "$PY" ]; then exec "$PY" -u "$HERE/reel_mcp.py"; fi
done
# last resort: Apple's python3 (only if the developer tools are installed, so it doesn't pop up an installer)
if xcode-select -p >/dev/null 2>&1; then exec /usr/bin/python3 -u "$HERE/reel_mcp.py"; fi
echo "Reel Studio isn't set up on this Mac yet. Install and open Reel Studio first." >&2
exit 1
