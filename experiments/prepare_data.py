#!/usr/bin/env python3
"""Download the public datasets and build fixed train/val/test splits.

Every download is pinned to a SHA-256, so results stay comparable between runs. Run this where
there is internet access; the other scripts work offline.
"""

from __future__ import annotations

import hashlib
import io
import json
import urllib.request
import zipfile

import pandas as pd
from sklearn.model_selection import train_test_split

from common import DATA, save_json

SEED = 42
HF = "https://huggingface.co/datasets"
CONVOKIT = "https://zissou.infosci.cornell.edu/convokit/datasets"
SOURCES = {
    "pavlick_train.csv": (
        f"{HF}/osyvokon/pavlick-formality-scores/resolve/904009d6f19d0d4eabb8f1471a92d49c839920d5/train.csv",
        "aa7449874891d139db8accfa6913502c5a8df9c134dfeb7d8421bf7709f8ae8d", "CC BY 3.0"),
    "pavlick_test.csv": (
        f"{HF}/osyvokon/pavlick-formality-scores/resolve/904009d6f19d0d4eabb8f1471a92d49c839920d5/test.csv",
        "43873f898de5e9721b9a8f93da931aad97ef9f188ff7ae6c0753f0a5f588339e", "CC BY 3.0"),
    "politeness_wikipedia.zip": (
        f"{CONVOKIT}/wikipedia-politeness-corpus/wikipedia-politeness-corpus.zip",
        "90ec6c2c6e05d064a805d2e4be4a8d442f370b31f0025798e8eaf62d0014ba48", "CC BY 4.0"),
    "politeness_stackexchange.zip": (
        f"{CONVOKIT}/stack-exchange-politeness-corpus/stack-exchange-politeness-corpus.zip",
        "d5be7586c3f4224cffdb45cf87af17b5ad17c0ed4d2d5f6560bcb201703681a3", "CC BY 4.0"),
    "contrast.jsonl": (
        f"{HF}/PhillipsLab/formal_informal_contrast/resolve/2b1ddc7bdafc931a905b8f2badaf934a63823320/data/train.jsonl",
        "6e85371d1002d0d7e262c9f5c8ec89c812e29c33e6767bc40171d39b3e7d5b97", "CC BY 4.0"),
    "synthstel_train.parquet": (
        f"{HF}/StyleDistance/synthstel/resolve/c3bd16c3fba3669c6cdedd5588870946fe150f2b/data/train-00000-of-00001.parquet",
        "e666735242ca6288d2c1cb0a49a3955b1a65f49c0c2743119dff0ba35c2a2faa", "MIT"),
    "synthstel_test.parquet": (
        f"{HF}/StyleDistance/synthstel/resolve/c3bd16c3fba3669c6cdedd5588870946fe150f2b/data/test-00000-of-00001.parquet",
        "c570f222cc25c0cc06e91430b6b4164ecfd0681a8a242431073bc6b2e3e771e6", "MIT"),
}


def fetch(name: str) -> bytes:
    url, sha, _ = SOURCES[name]
    path = DATA / "raw" / name
    if not path.exists():
        print(f"Downloading {name}")
        path.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url, timeout=120) as response:
            blob = response.read()
        if hashlib.sha256(blob).hexdigest() != sha:
            raise SystemExit(f"{name}: checksum mismatch, the source file has changed. Not using it.")
        path.write_bytes(blob)
    blob = path.read_bytes()
    if hashlib.sha256(blob).hexdigest() != sha:
        raise SystemExit(f"{path} is damaged. Delete it and run this again.")
    return blob


def norm(text: pd.Series) -> pd.Series:
    return text.str.lower().str.replace(r"\s+", " ", regex=True).str.strip()


def add_val(train: pd.DataFrame, share: float) -> pd.DataFrame:
    fit, val = train_test_split(train, test_size=share, random_state=SEED, stratify=train["label"])
    return pd.concat([fit.assign(split="train"), val.assign(split="val")])


def formality() -> pd.DataFrame:
    """Human ratings from -3 to 3. At or beyond 1 in either direction is formal/informal, the rest neutral."""
    def load(name):
        df = pd.read_csv(io.BytesIO(fetch(name))).rename(columns={"sentence": "text", "avg_score": "score"})
        df["label"] = "neutral"
        df.loc[df["score"] >= 1, "label"] = "formal"
        df.loc[df["score"] <= -1, "label"] = "informal"
        return df[~norm(df["text"]).duplicated()]

    train, test = load("pavlick_train.csv"), load("pavlick_test.csv")
    train = train[~norm(train["text"]).isin(set(norm(test["text"])))]
    return pd.concat([add_val(train, 0.1), test.assign(split="test")])


def politeness() -> pd.DataFrame:
    """Top vs bottom quarter by human politeness score, the labels the corpus authors provide.

    Trains on Wikipedia only. Stack Exchange is held out entirely, to show how well a model
    carries over to a different community.
    """
    def load(name, domain):
        with zipfile.ZipFile(io.BytesIO(fetch(name))) as zf:
            member = next(m for m in zf.namelist() if m.endswith("/utterances.jsonl"))
            rows = [json.loads(line) for line in zf.read(member).decode("utf-8").splitlines()]
        df = pd.DataFrame({
            "text": [r["text"] for r in rows],
            "score": [r["meta"]["Normalized Score"] for r in rows],
            "label": [{1: "polite", -1: "impolite"}.get(r["meta"]["Binary"]) for r in rows],
        })
        df = df.dropna(subset=["label"]).assign(domain=domain)
        return df[(df["text"].str.strip() != "") & ~norm(df["text"]).duplicated()]

    wiki = load("politeness_wikipedia.zip", "wikipedia")
    other = load("politeness_stackexchange.zip", "stack_exchange")
    wiki = wiki[~norm(wiki["text"]).isin(set(norm(other["text"])))]
    train, test = train_test_split(wiki, test_size=0.2, random_state=SEED, stratify=wiki["label"])
    return pd.concat([add_val(train, 0.125), test.assign(split="test"), other.assign(split="test")])


def rewrites() -> pd.DataFrame:
    """Formal/informal pairs. Both sources are AI-written, so they train the generator but are
    not the main evidence that it works; see rewrite_inputs()."""
    contrast = pd.read_json(io.BytesIO(fetch("contrast.jsonl")), lines=True)
    contrast = contrast.assign(source="contrast", group=norm(contrast["question"]))
    stel = pd.concat([pd.read_parquet(io.BytesIO(fetch(f"synthstel_{s}.parquet"))) for s in ("train", "test")])
    stel = stel[stel["feature"] == "Formal / Informal"].rename(columns={"positive": "formal", "negative": "informal"})
    stel = stel.assign(source="synthstel", group=norm(stel["formal"]))
    df = pd.concat([contrast, stel])[["formal", "informal", "source", "group"]]
    df = df[norm(df["formal"]) != norm(df["informal"])].drop_duplicates(["formal", "informal"])

    # Some questions repeat with different answers. Keep each question inside one split.
    groups = df["group"].drop_duplicates().sample(frac=1, random_state=SEED).tolist()
    n_test, n_val = round(len(groups) * 0.2), round(len(groups) * 0.1)
    where = {g: "test" if i < n_test else "val" if i < n_test + n_val else "train" for i, g in enumerate(groups)}
    df["split"] = df["group"].map(where)
    for fit, held in (("train", ("val", "test")), ("val", ("test",))):
        seen = df[df["split"].isin(held)]
        seen = set(norm(seen["formal"])) | set(norm(seen["informal"]))
        leaks = (df["split"] == fit) & (norm(df["formal"]).isin(seen) | norm(df["informal"]).isin(seen))
        df = df[~leaks]
    return df.drop(columns="group")


def rewrite_inputs(formality_df: pd.DataFrame, limit: int = 300) -> pd.DataFrame:
    """Real informal sentences written by people, taken from the formality test split."""
    df = formality_df[(formality_df["split"] == "test") & (formality_df["label"] == "informal")]
    df = df[df["text"].str.split().str.len().between(5, 40)]
    return df.sample(min(limit, len(df)), random_state=SEED)[["text", "domain", "score"]]


def main() -> None:
    form = formality()
    tables = {"formality": form, "politeness": politeness(), "rewrites": rewrites(),
              "rewrite_inputs": rewrite_inputs(form)}
    manifest = {"seed": SEED, "sources": {k: dict(zip(("url", "sha256", "license"), v)) for k, v in SOURCES.items()},
                "counts": {}}
    for name, df in tables.items():
        df.to_csv(DATA / f"{name}.csv", index=False, encoding="utf-8")
        keys = [c for c in ("split", "domain", "source", "label") if c in df]
        manifest["counts"][name] = {" / ".join(map(str, k)): int(v) for k, v in df.value_counts(keys, sort=False).items()}
        print(f"\n{name}: {len(df)} rows\n{df.value_counts(keys, sort=False).to_string()}")
    save_json(DATA / "manifest.json", manifest)


if __name__ == "__main__":
    main()
