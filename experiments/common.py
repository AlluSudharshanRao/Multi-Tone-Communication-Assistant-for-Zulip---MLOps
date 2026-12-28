"""Shared paths, label sets and metrics for the experiments."""

from __future__ import annotations

import json
import os
import platform
from pathlib import Path

import numpy as np
from sklearn.metrics import accuracy_score, f1_score

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("EXP_DATA", HERE / "data"))
RESULTS = Path(os.environ.get("EXP_RESULTS", HERE / "results"))
MODELS = Path(os.environ.get("EXP_MODELS", HERE / "models"))

# Formality uses this order so that a saved model lines up with the serving code's three outputs.
LABELS = {"formality": ["formal", "informal", "neutral"], "politeness": ["impolite", "polite"]}


def scores(y_true, y_pred, labels: list[str]) -> dict[str, float]:
    per_class = f1_score(y_true, y_pred, labels=labels, average=None, zero_division=0)
    return {
        "n": len(y_true),
        "accuracy": float(accuracy_score(y_true, y_pred)),
        "f1_macro": float(np.mean(per_class)),
        **{f"f1_{name}": float(v) for name, v in zip(labels, per_class)},
    }


def save_json(path: Path, obj) -> None:
    """Write via a temp file, so an interrupted job never leaves a half-written result."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2), encoding="utf-8")
    tmp.replace(path)


def environment() -> dict[str, str]:
    import torch
    import transformers

    return {
        "python": platform.python_version(),
        "torch": torch.__version__,
        "transformers": transformers.__version__,
        "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "none",
    }
