#!/bin/bash
# ---------------------------------------------------------------------------
# Local Transcriber - ONE-TIME setup.
#
# Needs internet ONCE to install the Python libraries (~300-500 MB of
# software). After this finishes, everything runs offline forever: your
# existing Whisper model is converted locally and no audio ever leaves
# this Mac.
# ---------------------------------------------------------------------------

cd "$(dirname "$0")" || exit 1

say_()   { printf '\n==> %s\n' "$1"; }
fail()   { printf '\n[ERROR] %s\n\n' "$1"; [ -t 0 ] && read -p "Press return to close... "; exit 1; }

say_ "Checking prerequisites"
command -v python3 >/dev/null 2>&1 || fail "python3 not found. Install Python 3 from python.org first."
command -v ffmpeg  >/dev/null 2>&1 || fail "ffmpeg not found. Install it with: brew install ffmpeg"
echo "  ok"

say_ "Creating Python environment (.venv)"
python3 -m venv .venv || fail "Could not create .venv"
.venv/bin/pip install --upgrade pip --quiet || fail "Could not upgrade pip"

say_ "Installing MLX Whisper libraries (one-time download, ~300-500 MB)"
.venv/bin/pip install mlx-whisper || fail "pip install failed - check your internet connection and re-run this script."

PT_MODEL="$HOME/.cache/whisper/medium.pt"

download_model() {
  echo "Downloading the converted Whisper medium model (~850 MB, one time)..."
  .venv/bin/python - <<'PY' || return 1
from huggingface_hub import snapshot_download
snapshot_download("mlx-community/whisper-medium-mlx-8bit", local_dir="models/medium")
print("  download ok")
PY
}

convert_model() {
  echo "Found your existing Whisper medium model:"
  echo "  $PT_MODEL"
  echo "Converting it to MLX format locally (no download, ~1-2 minutes)..."
  .venv/bin/python convert_model.py "$PT_MODEL" models/medium || return 1
  echo "  conversion ok"
}

say_ "Preparing the Whisper model"
if [ -f models/medium/weights.safetensors ] || [ -f models/medium/weights.npz ]; then
  echo "  model already converted - skipping"
elif [ -f "$PT_MODEL" ]; then
  convert_model || { echo "  [warn] conversion failed - falling back to a download"; download_model || fail "could not prepare the model"; }
else
  echo "No local .pt model found at $PT_MODEL"
  download_model || fail "could not download the model"
fi

say_ "Verifying everything works (runs offline)"
.venv/bin/python - <<'PY' || fail "verification failed - see the message above"
import numpy as np
import mlx_whisper
result = mlx_whisper.transcribe(
    np.zeros(16000, dtype=np.float32),   # 1 second of silence
    path_or_hf_repo="models/medium",
    language="en",
)
print("  model loaded and ran ok")
PY

printf '\nOK - setup complete. Double-click start.command to begin transcribing.\n'
[ -t 0 ] && read -p "Press return to close... "
exit 0
