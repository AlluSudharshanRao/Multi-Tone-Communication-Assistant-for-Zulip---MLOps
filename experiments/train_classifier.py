#!/usr/bin/env python3
"""Train one tone classifier and score it on held-out, human-labelled text.

  python train_classifier.py --task formality --model distilbert --seed 0

Models: majority (always the commonest label), tfidf_lr (TF-IDF + logistic regression), distilbert.
The validation split picks the settings; the test split is only used for the final score.
"""

from __future__ import annotations

import argparse
import time

import numpy as np
import pandas as pd

from common import DATA, LABELS, MODELS, RESULTS, environment, save_json, scores


def majority(train, val, test, labels, args):
    top = train["label"].mode()[0]
    return np.array([top] * len(test)), {}


def tfidf_lr(train, val, test, labels, args):
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline

    best = None
    for c in (0.3, 1, 3, 10):
        for weight in (None, "balanced"):
            pipe = make_pipeline(
                TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, max_features=20000),
                LogisticRegression(C=c, class_weight=weight, max_iter=2000),
            ).fit(train["text"], train["label"])
            f1 = scores(val["label"], pipe.predict(val["text"]), labels)["f1_macro"]
            if best is None or f1 > best[0]:
                best = (f1, pipe, {"C": c, "class_weight": weight, "val_f1_macro": f1})
    return best[1].predict(test["text"]), best[2]


def distilbert(train, val, test, labels, args):
    import torch
    from torch.utils.data import DataLoader
    from transformers import AutoModelForSequenceClassification, AutoTokenizer, get_linear_schedule_with_warmup, set_seed

    set_seed(args.seed)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    name = "distilbert-base-uncased"
    tok = AutoTokenizer.from_pretrained(name)
    model = AutoModelForSequenceClassification.from_pretrained(
        name, num_labels=len(labels), id2label=dict(enumerate(labels)), label2id={n: i for i, n in enumerate(labels)}
    ).to(device)

    def encode(df):
        ids = [labels.index(x) for x in df["label"]]
        return list(zip(tok(df["text"].tolist(), truncation=True, max_length=128)["input_ids"], ids))

    def collate(batch):
        out = tok.pad({"input_ids": [b[0] for b in batch]}, return_tensors="pt")
        out["labels"] = torch.tensor([b[1] for b in batch])
        return out.to(device)

    amp = torch.autocast(device, dtype=torch.bfloat16, enabled=device == "cuda")

    def predict(df):
        model.eval()
        preds = []
        with torch.no_grad(), amp:
            for batch in DataLoader(encode(df), batch_size=256, collate_fn=collate):
                preds += model(**batch).logits.argmax(-1).tolist()
        return np.array([labels[i] for i in preds])

    loader = DataLoader(encode(train), batch_size=args.batch_size, shuffle=True, collate_fn=collate)
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=0.01)
    steps = len(loader) * args.epochs
    sched = get_linear_schedule_with_warmup(opt, int(steps * 0.1), steps)

    best_f1, best_state, history = -1.0, None, []
    for epoch in range(args.epochs):
        model.train()
        for batch in loader:
            with amp:
                loss = model(**batch).loss
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            sched.step()
            opt.zero_grad()
        f1 = scores(val["label"], predict(val), labels)["f1_macro"]
        history.append(f1)
        print(f"epoch {epoch + 1}: val macro F1 {f1:.3f}", flush=True)
        if f1 > best_f1:
            best_f1, best_state = f1, {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
    model.load_state_dict(best_state)
    if args.save_model:
        out = MODELS / f"{args.task}_distilbert"
        model.save_pretrained(out)
        tok.save_pretrained(out)
        print(f"Saved model to {out}")
    return predict(test), {"lr": args.lr, "batch_size": args.batch_size, "epochs": args.epochs,
                           "val_f1_macro": best_f1, "val_history": history}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--task", choices=list(LABELS), required=True)
    ap.add_argument("--model", choices=["majority", "tfidf_lr", "distilbert"], required=True)
    ap.add_argument("--seed", type=int, default=0, help="only changes distilbert; the others are deterministic")
    ap.add_argument("--epochs", type=int, default=4)
    ap.add_argument("--batch-size", type=int, default=32)
    ap.add_argument("--lr", type=float, default=5e-5)
    ap.add_argument("--save-model", action="store_true")
    ap.add_argument("--limit", type=int, help="use this many rows per split, for a quick test run")
    args = ap.parse_args()

    out = RESULTS / "classifier" / f"{args.task}__{args.model}__seed{args.seed}.json"
    if out.exists() and not (args.save_model and not (MODELS / f"{args.task}_distilbert" / "config.json").exists()):
        print(f"Already done: {out}")
        return

    df = pd.read_csv(DATA / f"{args.task}.csv")
    parts = {s: g.reset_index(drop=True) for s, g in df.groupby("split")}
    if args.limit:
        parts = {s: g.sample(min(args.limit, len(g)), random_state=0).reset_index(drop=True) for s, g in parts.items()}
    labels, test = LABELS[args.task], parts["test"]
    start = time.perf_counter()
    pred, info = globals()[args.model](parts["train"], parts["val"], test, labels, args)

    # Politeness has a same-community and a new-community test set. They answer different
    # questions, so they are never pooled.
    metrics = {d: scores(g["label"], pred[g.index], labels) for d, g in test.groupby("domain")}
    if args.task == "formality":
        metrics["all"] = scores(test["label"], pred, labels)
    preds = test[["domain", "label"]].assign(pred=pred)
    out.parent.mkdir(parents=True, exist_ok=True)
    preds.to_csv(out.with_suffix(".csv"), index=False)
    save_json(out, {"task": args.task, "model": args.model, "seed": args.seed, "limit": args.limit,
                    "seconds": round(time.perf_counter() - start, 1), "settings": info, "test": metrics,
                    "environment": environment()})
    print({d: round(m["f1_macro"], 3) for d, m in metrics.items()})


if __name__ == "__main__":
    main()
