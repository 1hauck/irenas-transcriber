#!/usr/bin/env python3
"""
Convert an original OpenAI Whisper .pt checkpoint to MLX format.

Self-contained and fully offline: loads the PyTorch checkpoint with torch,
remaps the weights to mlx-whisper's layout, and saves them as
weights.safetensors + config.json (the filenames mlx-whisper expects).

Usage:
    .venv/bin/python convert_model.py [input.pt] [output_dir]

Defaults: ~/.cache/whisper/medium.pt -> ./models/medium
"""

import json
import sys
from dataclasses import asdict
from pathlib import Path

import mlx.core as mx
import torch
from mlx.utils import tree_flatten
from mlx_whisper.whisper import ModelDimensions, Whisper

DEFAULT_PT = Path.home() / ".cache" / "whisper" / "medium.pt"
DEFAULT_OUT = Path(__file__).resolve().parent / "models" / "medium"
DTYPE = mx.float16


def main() -> None:
    pt_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_PT
    out_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_OUT

    if not pt_path.is_file():
        sys.exit(f"Model file not found: {pt_path}")

    print(f"[convert] loading {pt_path} (takes a minute or two)")
    checkpoint = torch.load(str(pt_path), map_location="cpu", weights_only=False)
    weights = checkpoint["model_state_dict"]
    config = checkpoint["dims"]

    def remap(key, value):
        key = key.replace("mlp.0", "mlp1")
        key = key.replace("mlp.2", "mlp2")
        if "conv" in key and value.ndim == 3:
            value = value.swapaxes(1, 2)
        if isinstance(value, torch.Tensor):
            value = mx.array(value.detach())
        return key, value.astype(DTYPE)

    # Whisper's MLX model computes the encoder positional embedding itself.
    weights.pop("encoder.positional_embedding", None)
    weights = dict(remap(k, v) for k, v in weights.items())

    print("[convert] building the MLX model")
    model = Whisper(ModelDimensions(**config), DTYPE)
    model.load_weights(list(weights.items()), strict=False)

    out_dir.mkdir(parents=True, exist_ok=True)
    weights_out = dict(tree_flatten(model.parameters()))
    print(f"[convert] saving {out_dir / 'weights.safetensors'}")
    mx.save_safetensors(str(out_dir / "weights.safetensors"), weights_out)

    config = asdict(model.dims)
    config["model_type"] = "whisper"
    (out_dir / "config.json").write_text(json.dumps(config, indent=4) + "\n")
    print("[convert] done")


if __name__ == "__main__":
    main()
