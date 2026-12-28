#!/usr/bin/env python3
"""Time the project's real CPU serving classes: PyTorch, ONNX Runtime and INT8.

This loads the same code the deployed service uses (serving/classifier/), with DUMMY_MODE off.
The dummy mode sleeps for a made-up time, so its timings must never be reported.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time

import numpy as np
import pandas as pd

from common import DATA, HERE, LABELS, MODELS, RESULTS, save_json, scores

BACKENDS = {"pytorch": ("model", "ToneClassifier"), "onnx": ("model_onnx", "OnnxToneClassifier"),
            "int8": ("model_quantized", "QuantizedToneClassifier")}


def worker(backend: str, limit: int) -> None:
    import torch

    torch.set_num_threads(int(os.environ["ORT_THREADS"]))
    sys.path.insert(0, str(HERE.parent / "serving" / "classifier"))
    module, cls = BACKENDS[backend]
    module = __import__(module)
    clf = getattr(module, cls)()
    test = pd.read_csv(DATA / "formality.csv").query("split == 'test'")
    test = test.sample(min(limit, len(test)), random_state=0)
    names = dict(zip(module.LABELS, LABELS["formality"]))  # the service's label names, by position
    for text in test["text"].head(20):
        clf.predict(text)
    times, preds = [], []
    for text in test["text"]:
        t0 = time.perf_counter()
        result = clf.predict(text)
        times.append((time.perf_counter() - t0) * 1000)
        preds.append(names[result["predicted_tone"]])
    print("RESULT " + json.dumps({"p50_ms": float(np.percentile(times, 50)), "p95_ms": float(np.percentile(times, 95)), "sentences": len(test),
                                  "f1_macro": scores(test["label"], preds, LABELS["formality"])["f1_macro"]}))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--limit", type=int, default=2000, help="most test sentences per round")
    ap.add_argument("--worker", choices=list(BACKENDS), help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.worker:
        worker(args.worker, args.limit)
        return

    model = MODELS / "formality_distilbert"
    if not (model / "config.json").exists():
        raise SystemExit("Train the formality model first, with --save-model.")
    runs = {b: [] for b in BACKENDS}
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "DUMMY_MODE": "false", "MODEL_PATH": str(model), "ONNX_PATH": f"{tmp}/classifier.onnx",
               "ORT_THREADS": str(args.threads), "OMP_NUM_THREADS": str(args.threads), "CUDA_VISIBLE_DEVICES": ""}
        for i in range(args.rounds):  # alternate backends, so a slow spell on the machine hits all of them
            for b in BACKENDS:
                p = subprocess.run([sys.executable, __file__, "--worker", b, "--limit", str(args.limit)],
                                   env=env, capture_output=True, text=True)
                if p.returncode:
                    raise SystemExit(f"{b} failed:\n{p.stderr[-3000:]}")
                runs[b].append(json.loads(p.stdout.split("RESULT ")[-1]))
                print(i + 1, b, {k: round(v, 3) for k, v in runs[b][-1].items()}, flush=True)
    summary = {b: {k: statistics.median(r[k] for r in rs) for k in rs[0]} for b, rs in runs.items()}
    save_json(RESULTS / "benchmark.json", {
        "threads": args.threads, "rounds": args.rounds, "sentences": summary["pytorch"]["sentences"], "summary": summary, "runs": runs,
        "cpu": next((l.split(":")[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name")), "")
        if os.path.exists("/proc/cpuinfo") else platform.processor()})


if __name__ == "__main__":
    main()
