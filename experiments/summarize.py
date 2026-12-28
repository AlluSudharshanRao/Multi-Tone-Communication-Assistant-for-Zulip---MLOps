#!/usr/bin/env python3
"""Collect every result into results/RESULTS.md."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from common import LABELS, RESULTS, scores

LIMITED = "\n> **Test run on a small sample. Do not quote these numbers.**\n"
TESTS = {("formality", "all"): "Formality, 3 classes", ("politeness", "wikipedia"): "Politeness, same community",
         ("politeness", "stack_exchange"): "Politeness, new community"}


def spread(values) -> str:
    v = np.asarray(list(values), dtype=float)
    return f"{v.mean():.3f}" + (f" ± {v.std(ddof=1):.3f}" if len(v) > 1 else "")


def table(df: pd.DataFrame) -> str:
    lines = ["| " + " | ".join(df.columns) + " |", "|" + " --- |" * len(df.columns)]
    return "\n".join(lines + ["| " + " | ".join(map(str, r)) + " |" for r in df.itertuples(index=False)])


def gain(task: str, domain: str, rounds: int = 2000) -> str:
    """DistilBERT minus TF-IDF macro F1, with a 95% interval from resampling the test sentences."""
    folder, rng = RESULTS / "classifier", np.random.default_rng(0)
    load = lambda f: (lambda d: d if domain == "all" else d[d["domain"] == domain])(pd.read_csv(f))
    bert = [load(f) for f in sorted(folder.glob(f"{task}__distilbert__seed*.csv"))]
    base = [load(f) for f in folder.glob(f"{task}__tfidf_lr__seed0.csv")]
    if not bert or not base or len(bert[0]) != len(base[0]):
        return "-"
    labels = LABELS[task]
    code = lambda s: s.map({n: i for i, n in enumerate(labels)}).to_numpy()
    truth, base_pred, bert_preds = code(base[0]["label"]), code(base[0]["pred"]), [code(b["pred"]) for b in bert]

    def f1(pred, idx):
        cm = np.bincount(truth[idx] * len(labels) + pred[idx], minlength=len(labels) ** 2).reshape(len(labels), -1)
        return np.mean(2 * np.diag(cm) / np.maximum(cm.sum(0) + cm.sum(1), 1))

    diff = lambda idx: np.mean([f1(p, idx) for p in bert_preds]) - f1(base_pred, idx)
    n = len(truth)
    low, high = np.percentile([diff(rng.integers(0, n, n)) for _ in range(rounds)], [2.5, 97.5])
    return f"{diff(np.arange(n)):+.3f} ({low:+.3f} to {high:+.3f})"


def main() -> None:
    out, limited = ["# Results\n"], False
    runs = [json.loads(f.read_text()) for f in sorted((RESULTS / "classifier").glob("*.json"))]
    if runs:
        limited |= any(r["limit"] for r in runs)
        rows = []
        for (task, domain), title in TESTS.items():
            row = {"Test": title, "Sentences": next((r["test"][domain]["n"] for r in runs if r["task"] == task), "-")}
            for model, name in (("majority", "Always commonest"), ("tfidf_lr", "TF-IDF + LR"), ("distilbert", "DistilBERT")):
                got = [r["test"][domain]["f1_macro"] for r in runs if r["task"] == task and r["model"] == model]
                row[name] = spread(got) if got else "-"
            rows.append({**row, "DistilBERT gain (95% interval)": gain(task, domain)})
        seeds = len({r["seed"] for r in runs if r["model"] == "distilbert"})
        gpus = sorted({r["environment"]["gpu"] for r in runs if r["model"] == "distilbert"})
        out += [f"## Classifier\n\nMacro F1 on human-labelled text. DistilBERT: mean ± standard deviation over {seeds} "
                f"seed(s), on {', '.join(gpus)}.\n", table(pd.DataFrame(rows)), ""]

    path = RESULTS / "generator" / "scores.json"
    if path.exists():
        infos = [json.loads(f.read_text()) for f in (RESULTS / "generator").glob("*__lora__seed*.json")]
        limited |= any(i["limit"] for i in infos)
        df = pd.DataFrame(json.loads(path.read_text()))
        df["system"] = df["system"].str.replace(r"__seed\d+$", "", regex=True).str.replace("__", " ")
        out.append("## Generator\n\n`Success` = right tone, meaning kept, and not a copy (see score_rewrites.py). "
                   "The tone judge is the formality classifier above, so its errors carry over.\n")
        for test_set, title in {"human_informal": "Real informal sentences, rewritten as formal (main result)",
                                "ai_pairs": "AI-written test pairs, rewritten as formal"}.items():
            part = df[df["test_set"] == test_set]
            rows = [{"System": s, "Success": spread(g["success"]), "Right tone": spread(g["tone_ok"]),
                     "Similarity": spread(g["similarity"]), "Copied": spread(g["copied"])} for s, g in part.groupby("system")]
            out += [f"### {title} (n={part['n'].iloc[0]})\n", table(pd.DataFrame(rows)), ""]

    path = RESULTS / "benchmark.json"
    if path.exists():
        b = json.loads(path.read_text())
        limited |= b["sentences"] < 1000
        rows = [{"Backend": k, "p50 ms": f"{v['p50_ms']:.1f}", "p95 ms": f"{v['p95_ms']:.1f}", "Macro F1": f"{v['f1_macro']:.3f}"}
                for k, v in b["summary"].items()]
        out += [f"## Serving speed\n\nOne sentence at a time, {b['threads']} CPU threads on {b['cpu']}, median of "
                f"{b['rounds']} rounds of {b['sentences']} sentences. Model time only, no network.\n", table(pd.DataFrame(rows)), ""]

    if limited:
        out.insert(1, LIMITED)
    text = "\n".join(out)
    (RESULTS / "RESULTS.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
