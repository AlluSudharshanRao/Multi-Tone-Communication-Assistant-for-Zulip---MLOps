"""Let Kubernetes Job env vars override the hyperparameters in a training YAML config."""

from __future__ import annotations

import os
from typing import Any

# env var -> (type, key in the DistilBERT config's model.params, key in the LLM config's training)
_OVERRIDES = {
    "NUM_EPOCHS": (float, "num_epochs", "num_train_epochs"),
    "BATCH_SIZE": (int, "batch_size", "per_device_train_batch_size"),
    "LEARNING_RATE": (float, "learning_rate", "learning_rate"),
}


def apply_env_overrides(cfg: dict[str, Any]) -> dict[str, Any]:
    """Update cfg in place from NUM_EPOCHS, BATCH_SIZE and LEARNING_RATE, and return it.

    Unset or blank variables keep the YAML value. The sklearn configs have none of these
    settings, so they are left alone.
    """
    if "training" in cfg:
        target, key_index = cfg["training"], 2
    elif (cfg.get("model") or {}).get("type") == "distilbert":
        target, key_index = cfg["model"].setdefault("params", {}), 1
    else:
        return cfg

    for name, spec in _OVERRIDES.items():
        raw = os.environ.get(name, "").strip()
        if raw:
            target[spec[key_index]] = spec[0](raw)
            print(f"[config] {spec[key_index]}={target[spec[key_index]]} (from {name})")
    return cfg
