#!/bin/bash
# ---------------------------------------------------------------------------
# Local Transcriber - daily launcher.
# Starts the local server and opens the page in your browser.
# Keep this Terminal window open while transcribing; close it (or Ctrl+C)
# to stop the app.
# ---------------------------------------------------------------------------

cd "$(dirname "$0")" || exit 1

if [ ! -x .venv/bin/python ]; then
  echo "Not set up yet - double-click setup.command first."
  [ -t 0 ] && read -p "Press return to close... "
  exit 1
fi

exec .venv/bin/python server.py
