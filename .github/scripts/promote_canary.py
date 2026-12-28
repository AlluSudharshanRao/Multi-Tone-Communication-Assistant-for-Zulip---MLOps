#!/usr/bin/env python3
"""Move the prod alias to the canary model versions if they pass the production gates.

Gates use the metrics of the runs that produced the canary versions, not "the latest run",
so prod can only ever receive the model that was just smoke-tested.

Exit codes: 0 = promoted, or gates failed and prod was left alone; 1 = could not tell or
could not promote. Writes promoted=true|false to $GITHUB_OUTPUT.
"""

from __future__ import annotations

import argparse
import os
import sys

import requests

CLASSIFIER = "tone-classifier"
GENERATOR = "tone-generator-lora"
TONES = ("formal", "friendly", "neutral")
MIN_F1_MACRO = 0.70
MIN_WORST_CLASS_F1 = 0.55
MAX_GENERATOR_LOSS = 3.0
TIMEOUT = 15


class Mlflow:
    def __init__(self, base_url: str):
        self.api = f"{base_url.rstrip('/')}/api/2.0/mlflow"

    def version_for_alias(self, name: str, alias: str) -> dict | None:
        resp = requests.get(
            f"{self.api}/registered-models/alias", params={"name": name, "alias": alias}, timeout=TIMEOUT
        )
        # A missing alias is reported as 400 or 404 depending on the server version.
        if resp.status_code in (400, 404):
            return None
        resp.raise_for_status()
        return resp.json()["model_version"]

    def set_alias(self, name: str, alias: str, version: str) -> None:
        requests.post(
            f"{self.api}/registered-models/alias",
            json={"name": name, "alias": alias, "version": version},
            timeout=TIMEOUT,
        ).raise_for_status()

    def delete_alias(self, name: str, alias: str) -> None:
        requests.delete(
            f"{self.api}/registered-models/alias", json={"name": name, "alias": alias}, timeout=TIMEOUT
        ).raise_for_status()

    def run_metrics(self, run_id: str) -> dict[str, float]:
        resp = requests.get(f"{self.api}/runs/get", params={"run_id": run_id}, timeout=TIMEOUT)
        resp.raise_for_status()
        return {m["key"]: float(m["value"]) for m in resp.json()["run"]["data"].get("metrics", [])}


def gate_failures(classifier: dict[str, float], generator: dict[str, float]) -> list[str]:
    """Reasons not to promote. A missing metric is a failure, never a pass."""
    failures = []

    def require(label: str, value: float | None, ok) -> None:
        # `not ok(value)` also rejects NaN, which compares false to everything.
        if value is None or not ok(value):
            failures.append(f"{label}={'missing' if value is None else round(value, 4)}")

    require("f1_macro", classifier.get("f1_macro"), lambda v: v >= MIN_F1_MACRO)
    for tone in TONES:
        require(f"f1_{tone}", classifier.get(f"f1_{tone}"), lambda v: v >= MIN_WORST_CLASS_F1)
    loss_key = "last_eval_loss" if "last_eval_loss" in generator else "last_train_loss"
    require(loss_key, generator.get(loss_key), lambda v: v <= MAX_GENERATOR_LOSS)
    return failures


def promote(client: Mlflow) -> bool:
    canary = {}
    for name in (CLASSIFIER, GENERATOR):
        version = client.version_for_alias(name, "canary")
        if version is None:
            raise RuntimeError(f"{name} has no canary alias")
        canary[name] = version

    failures = gate_failures(
        client.run_metrics(canary[CLASSIFIER]["run_id"]), client.run_metrics(canary[GENERATOR]["run_id"])
    )
    if failures:
        print(f"[promote] Gates FAILED: {', '.join(failures)}. Canary keeps the new model; prod NOT updated.")
        return False

    previous = {name: client.version_for_alias(name, "prod") for name in canary}
    attempted: list[str] = []
    try:
        for name, version in canary.items():
            attempted.append(name)
            client.set_alias(name, "prod", version["version"])
            print(f"[promote] {name}@prod -> v{version['version']}")
    except requests.RequestException:
        # The two models are released as a pair, so never leave prod half-updated.
        for name in attempted:
            old = previous[name]
            print(f"[promote] Restoring {name}@prod -> {'unset' if old is None else 'v' + old['version']}")
            if old is None:
                client.delete_alias(name, "prod")
            else:
                client.set_alias(name, "prod", old["version"])
        raise
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mlflow-url", default="http://127.0.0.1:15000")
    args = parser.parse_args()
    try:
        promoted = promote(Mlflow(args.mlflow_url))
    except (requests.RequestException, RuntimeError, KeyError) as exc:
        print(f"::error::[promote] {exc}", file=sys.stderr)
        return 1
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as f:
            f.write(f"promoted={'true' if promoted else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
