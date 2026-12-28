#!/usr/bin/env python3
"""Score every saved set of rewrites.

  tone_ok     the formality classifier (trained on human ratings) agrees with the requested tone
  similarity  cosine similarity of MiniLM sentence embeddings, source vs rewrite (is the meaning kept?)
  copied      the rewrite is just the input
  success     tone_ok, similarity of at least 0.7, and not copied
  chrf        overlap with the reference rewrite, where there is one

The success threshold was fixed before any results were seen. Two controls are scored the same
way: "copy" (return the input) and "reference" (the dataset's own rewrite).
"""

from __future__ import annotations

import pandas as pd
import torch
from sacrebleu.metrics import CHRF
from transformers import AutoModel, AutoModelForSequenceClassification, AutoTokenizer

from common import MODELS, RESULTS, save_json

SIMILARITY = 0.7
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"


def batches(items, size=128):
    for i in range(0, len(items), size):
        yield items[i:i + size]


@torch.no_grad()
def judge(texts: list[str]) -> list[str]:
    path = MODELS / "formality_distilbert"
    tok = AutoTokenizer.from_pretrained(path)
    model = AutoModelForSequenceClassification.from_pretrained(path).to(DEVICE).eval()
    out = []
    for b in batches(texts):
        logits = model(**tok(b, return_tensors="pt", padding=True, truncation=True, max_length=128).to(DEVICE)).logits
        out += [model.config.id2label[i] for i in logits.argmax(-1).tolist()]
    return out


@torch.no_grad()
def embed(texts: list[str]) -> torch.Tensor:
    name = "sentence-transformers/all-MiniLM-L6-v2"
    tok, model, out = AutoTokenizer.from_pretrained(name), AutoModel.from_pretrained(name).to(DEVICE).eval(), []
    for b in batches(texts):
        enc = tok(b, return_tensors="pt", padding=True, truncation=True, max_length=256).to(DEVICE)
        mask = enc["attention_mask"].unsqueeze(-1)
        vec = (model(**enc).last_hidden_state * mask).sum(1) / mask.sum(1)
        out.append(torch.nn.functional.normalize(vec, dim=-1).cpu())
    return torch.cat(out)


def main() -> None:
    folder = RESULTS / "generator"
    files = sorted(folder.glob("*__base.csv")) + sorted(folder.glob("*__lora__seed*.csv"))
    if not files:
        raise SystemExit("No rewrites found. Run train_generator.py first.")
    frames = [pd.read_csv(f, keep_default_na=False).assign(system=f.stem) for f in files]
    pairs = frames[0]
    frames.append(pairs.assign(system="copy", output=pairs["source"]))
    ref = pairs[pairs["reference"] != ""]
    frames.append(ref.assign(system="reference", output=ref["reference"]))
    df = pd.concat(frames, ignore_index=True)

    norm = lambda s: s.str.lower().str.split().str.join(" ")
    df["tone_ok"] = [p == t for p, t in zip(judge(df["output"].tolist()), df["tone"])]
    df["similarity"] = (embed(df["source"].tolist()) * embed(df["output"].tolist())).sum(1).numpy()
    df["copied"] = norm(df["source"]) == norm(df["output"])
    df.loc[df["output"].str.strip() == "", ["tone_ok", "similarity"]] = [False, 0.0]
    df["success"] = df["tone_ok"] & (df["similarity"] >= SIMILARITY) & ~df["copied"]
    df.to_csv(folder / "scored.csv", index=False)

    rows = []
    for (system, test_set, tone), g in df.groupby(["system", "test_set", "tone"]):
        row = {"system": system, "test_set": test_set, "tone": tone, "n": len(g),
               **{m: float(g[m].mean()) for m in ("success", "tone_ok", "similarity", "copied")}}
        if (g["reference"] != "").all():
            row["chrf"] = CHRF().corpus_score(g["output"].tolist(), [g["reference"].tolist()]).score
        rows.append(row)
    save_json(folder / "scores.json", rows)
    print(pd.DataFrame(rows).round(3).to_string(index=False))


if __name__ == "__main__":
    main()
