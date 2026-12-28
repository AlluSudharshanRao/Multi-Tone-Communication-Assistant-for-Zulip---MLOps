#!/usr/bin/env python3
"""Fine-tune a small instruct model with LoRA to make text formal, and save its rewrites.

  python train_generator.py --base-model HuggingFaceTB/SmolLM2-135M-Instruct --seed 0

Writes the untuned model's rewrites once (the "before") and the tuned model's rewrites per seed
(the "after"). score_rewrites.py then scores them all the same way.
"""

from __future__ import annotations

import argparse
import math
import time

import pandas as pd
import torch
from peft import LoraConfig, get_peft_model, get_peft_model_state_dict, set_peft_model_state_dict
from torch.utils.data import DataLoader
from transformers import AutoModelForCausalLM, AutoTokenizer, get_linear_schedule_with_warmup, set_seed

from common import DATA, MODELS, RESULTS, environment, save_json

# Same wording as training_proj15-main/training/configs/llm_generator_small.yaml
SYSTEM = ("You rewrite short workplace chat messages. Follow the requested tone exactly. "
          "Output only the rewritten message, no quotes or preamble.")
# Only this direction: the "informal" side of the training pairs is mostly judged neutral or formal,
# so it can serve as input but not as an example of informal writing.
TONE = "formal"


def load_tests(limit: int | None) -> pd.DataFrame:
    """Two test sets: unseen AI-written pairs, and informal sentences written by real people."""
    pairs = pd.read_csv(DATA / "rewrites.csv").query("split == 'test'")
    human = pd.read_csv(DATA / "rewrite_inputs.csv")
    parts = [
        pd.DataFrame({"test_set": "ai_pairs", "tone": TONE, "source": pairs["informal"], "reference": pairs["formal"]}),
        pd.DataFrame({"test_set": "human_informal", "tone": TONE, "source": human["text"], "reference": ""}),
    ]
    if limit:
        parts = [p.head(limit) for p in parts]
    return pd.concat(parts, ignore_index=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-model", default="HuggingFaceTB/SmolLM2-135M-Instruct")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--epochs", type=int, default=5)
    ap.add_argument("--batch-size", type=int, default=16)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--lora-r", type=int, default=16)
    ap.add_argument("--limit", type=int, help="use this many rows, for a quick test run")
    args = ap.parse_args()

    short = args.base_model.split("/")[-1]
    out = RESULTS / "generator"
    base_file, tuned_file = out / f"{short}__base.csv", out / f"{short}__lora__seed{args.seed}.csv"
    info_file = tuned_file.with_suffix(".json")
    if base_file.exists() and info_file.exists():
        print(f"Already done: {info_file}")
        return
    out.mkdir(parents=True, exist_ok=True)

    set_seed(args.seed)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    tok = AutoTokenizer.from_pretrained(args.base_model)
    tok.pad_token = tok.pad_token or tok.eos_token
    model = AutoModelForCausalLM.from_pretrained(args.base_model, torch_dtype=torch.float32).to(device)
    amp = torch.autocast(device, dtype=torch.bfloat16, enabled=device == "cuda")
    tests = load_tests(args.limit)

    def prompt(tone: str, text: str) -> str:
        return tok.apply_chat_template(
            [{"role": "system", "content": SYSTEM}, {"role": "user", "content": f"Tone: {tone}\nMessage: {text}"}],
            tokenize=False, add_generation_prompt=True)

    def rewrite(path) -> None:
        model.eval()
        tok.padding_side = "left"
        prompts, outputs = [prompt(t, s) for t, s in zip(tests["tone"], tests["source"])], []
        size = 64 if device == "cuda" else 8
        for i in range(0, len(prompts), size):
            enc = tok(prompts[i:i + size], return_tensors="pt", padding=True, add_special_tokens=False).to(device)
            with torch.no_grad(), amp:
                gen = model.generate(**enc, max_new_tokens=96, do_sample=False, pad_token_id=tok.pad_token_id)
            outputs += tok.batch_decode(gen[:, enc["input_ids"].shape[1]:], skip_special_tokens=True)
        tests.assign(output=[" ".join(o.split()) for o in outputs]).to_csv(path, index=False)

    if not base_file.exists():
        rewrite(base_file.with_suffix(".tmp"))
        base_file.with_suffix(".tmp").replace(base_file)

    def encode(split: str) -> list[tuple[list[int], list[int]]]:
        df = pd.read_csv(DATA / "rewrites.csv").query("split == @split")
        if args.limit:
            df = df.head(args.limit)
        rows = []
        for text, target in zip(df["informal"], df["formal"]):
            p = tok(prompt(TONE, text), add_special_tokens=False)["input_ids"]
            t = tok(target + tok.eos_token, add_special_tokens=False)["input_ids"]
            rows.append((p + t, [-100] * len(p) + t))  # learn from the rewrite, not the prompt
        return rows

    def collate(batch):
        width = max(len(b[0]) for b in batch)
        pad = lambda seq, value: seq + [value] * (width - len(seq))
        return {
            "input_ids": torch.tensor([pad(i, tok.pad_token_id) for i, _ in batch]).to(device),
            "labels": torch.tensor([pad(l, -100) for _, l in batch]).to(device),
            "attention_mask": torch.tensor([pad([1] * len(i), 0) for i, _ in batch]).to(device),
        }

    model = get_peft_model(model, LoraConfig(r=args.lora_r, lora_alpha=2 * args.lora_r, lora_dropout=0.05,
                                             target_modules=["q_proj", "v_proj"], task_type="CAUSAL_LM"))
    model.print_trainable_parameters()
    train = DataLoader(encode("train"), batch_size=args.batch_size, shuffle=True, collate_fn=collate)
    val = DataLoader(encode("val"), batch_size=args.batch_size, collate_fn=collate)
    opt = torch.optim.AdamW((p for p in model.parameters() if p.requires_grad), lr=args.lr)
    steps = len(train) * args.epochs
    sched = get_linear_schedule_with_warmup(opt, int(steps * 0.06), steps)

    start, best, history = time.perf_counter(), (math.inf, None), []
    for epoch in range(args.epochs):
        model.train()
        for batch in train:
            with amp:
                loss = model(**batch).loss
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            sched.step()
            opt.zero_grad()
        model.eval()
        with torch.no_grad(), amp:
            val_loss = sum(model(**b).loss.item() for b in val) / len(val)
        history.append(val_loss)
        print(f"epoch {epoch + 1}: val loss {val_loss:.3f}", flush=True)
        if val_loss < best[0]:
            best = (val_loss, {k: v.detach().cpu().clone() for k, v in get_peft_model_state_dict(model).items()})
    set_peft_model_state_dict(model, best[1])
    seconds = time.perf_counter() - start
    model.save_pretrained(MODELS / f"{short}_lora_seed{args.seed}")
    rewrite(tuned_file)
    save_json(info_file, {"base_model": args.base_model, "seed": args.seed, "limit": args.limit,
                          "train_seconds": round(seconds, 1), "val_loss": history,
                          "settings": {k: getattr(args, k) for k in ("epochs", "batch_size", "lr", "lora_r")},
                          "environment": environment()})


if __name__ == "__main__":
    main()
