from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any


TONE_LABELS = ("formal", "friendly", "neutral")


def _normalize_text(text: str) -> str:
    return " ".join((text or "").strip().split())


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_classifier_rows(path: Path, source: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            text = _normalize_text(row.get("text", ""))
            tone = (row.get("tone") or "").strip()
            if text and tone in TONE_LABELS:
                split = (row.get("split") or "train").strip().lower()
                if split not in {"train", "val", "test"}:
                    split = "train"
                rows.append({"text": text, "tone": tone, "split": split, "source": source})
    return rows


def _load_generator_examples(path: Path) -> list[dict[str, str]]:
    examples: list[dict[str, str]] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            original = _normalize_text(obj.get("original_text", ""))
            if not original:
                continue
            example = {"original_text": original}
            if all(_normalize_text(obj.get(tone, "")) for tone in TONE_LABELS):
                for tone in TONE_LABELS:
                    example[tone] = _normalize_text(obj[tone])
                examples.append(example)
    return examples


def _extract_feedback_rows(obj: Any) -> list[dict[str, Any]]:
    if isinstance(obj, list):
        out: list[dict[str, Any]] = []
        for item in obj:
            out.extend(_extract_feedback_rows(item))
        return out
    if isinstance(obj, dict):
        if "records" in obj and isinstance(obj["records"], list):
            return _extract_feedback_rows(obj["records"])
        return [obj]
    return []


def _load_feedback_rows(feedback_dir: Path | None) -> list[dict[str, Any]]:
    if feedback_dir is None or not feedback_dir.exists():
        return []
    rows: list[dict[str, Any]] = []
    for path in sorted(feedback_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() == ".jsonl":
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line:
                    rows.extend(_extract_feedback_rows(json.loads(line)))
        elif path.suffix.lower() == ".json":
            rows.extend(_extract_feedback_rows(_load_json(path)))
    return rows


def _feedback_tone_label(row: dict[str, Any]) -> str | None:
    for key in ("tone", "tone_requested", "selected_tone", "rewrite_style"):
        tone = str(row.get(key) or "").strip().lower()
        if tone in TONE_LABELS:
            return tone
    return None


def _feedback_original_text(row: dict[str, Any]) -> str:
    candidates = [
        row.get("original_text"),
        row.get("original_message"),
        (row.get("input") or {}).get("original_message") if isinstance(row.get("input"), dict) else None,
        (row.get("input") or {}).get("text") if isinstance(row.get("input"), dict) else None,
        row.get("text"),
    ]
    for value in candidates:
        text = _normalize_text(str(value or ""))
        if text:
            return text
    return ""


def _feedback_rewrite_text(row: dict[str, Any]) -> str:
    candidates = [
        row.get("rewritten_text"),
        row.get("selected_rewrite"),
        row.get("rewrite_text"),
        row.get("text"),
        (row.get("output") or {}).get("rewritten_message") if isinstance(row.get("output"), dict) else None,
        (row.get("output") or {}).get("text") if isinstance(row.get("output"), dict) else None,
    ]
    for value in candidates:
        text = _normalize_text(str(value or ""))
        if text:
            return text
    return ""


def _feedback_helpful(row: dict[str, Any]) -> bool:
    helpful = row.get("helpful")
    if isinstance(helpful, bool):
        return helpful
    if isinstance(helpful, str):
        return helpful.strip().lower() in {"1", "true", "yes", "accepted", "upvote"}
    reaction = str(row.get("reaction") or row.get("label") or "").strip().lower()
    return reaction in {"up", "thumbs_up", "+1", "helpful", "accepted"}


def _build_classifier_rows(
    seed_rows: list[dict[str, str]],
    feedback_rows: list[dict[str, Any]],
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    dedup: dict[tuple[str, str], dict[str, str]] = {
        (row["text"], row["tone"]): dict(row) for row in seed_rows
    }
    added_feedback = 0
    for row in feedback_rows:
        tone = _feedback_tone_label(row)
        text = _feedback_original_text(row)
        if tone and text:
            key = (text, tone)
            if key not in dedup:
                dedup[key] = {"text": text, "tone": tone, "split": "train", "source": "feedback"}
                added_feedback += 1
    return list(dedup.values()), {
        "seed_rows": len(seed_rows),
        "feedback_rows_used": added_feedback,
        "final_rows": len(dedup),
    }


def _build_generator_examples(
    seed_examples: list[dict[str, str]],
    feedback_rows: list[dict[str, Any]],
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    examples: dict[str, dict[str, str]] = {
        ex["original_text"]: dict(ex) for ex in seed_examples
    }
    feedback_updates = 0
    coverage = defaultdict(int)
    for row in feedback_rows:
        if not _feedback_helpful(row):
            continue
        original = _feedback_original_text(row)
        tone = _feedback_tone_label(row)
        rewrite = _feedback_rewrite_text(row)
        if not (original and tone and rewrite):
            continue
        current = examples.setdefault(original, {"original_text": original})
        if current.get(tone) != rewrite:
            current[tone] = rewrite
            feedback_updates += 1
            coverage[tone] += 1

    full_examples = [ex for ex in examples.values() if all(ex.get(tone) for tone in TONE_LABELS)]
    full_examples.sort(key=lambda ex: ex["original_text"])
    return full_examples, {
        "seed_examples": len(seed_examples),
        "feedback_updates": feedback_updates,
        "feedback_tone_coverage": dict(coverage),
        "final_examples": len(full_examples),
    }


def _write_classifier_csv(path: Path, rows: list[dict[str, str]]) -> None:
    include_split = any(row.get("split") for row in rows)
    fieldnames = ["text", "tone", "split"] if include_split else ["text", "tone"]
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            payload = {"text": row["text"], "tone": row["tone"]}
            if include_split:
                payload["split"] = row.get("split", "train")
            writer.writerow(payload)


def _write_generator_jsonl(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _split_examples(rows: list[dict[str, str]], eval_fraction: float) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    if len(rows) < 2 or eval_fraction <= 0:
        return rows, []
    eval_count = max(1, int(round(len(rows) * eval_fraction)))
    eval_count = min(eval_count, len(rows) - 1)
    return rows[:-eval_count], rows[-eval_count:]


def _stable_key(*parts: str) -> str:
    return hashlib.sha256("||".join(parts).encode("utf-8")).hexdigest()


def _cap_classifier_rows(
    rows: list[dict[str, str]],
    *,
    train_limit: int | None,
    val_limit: int | None,
    test_limit: int | None,
) -> list[dict[str, str]]:
    limits = {"train": train_limit, "val": val_limit, "test": test_limit}
    capped: list[dict[str, str]] = []
    for split in ("train", "val", "test"):
        split_rows = [row for row in rows if row.get("split", "train") == split]
        limit = limits[split]
        if limit is None or len(split_rows) <= limit:
            capped.extend(split_rows)
            continue
        quota = max(1, limit // len(TONE_LABELS))
        tone_buckets = {
            tone: sorted(
                [row for row in split_rows if row["tone"] == tone],
                key=lambda row: _stable_key(split, row["tone"], row["text"]),
            )
            for tone in TONE_LABELS
        }
        selected: list[dict[str, str]] = []
        remainders: list[dict[str, str]] = []
        for tone in TONE_LABELS:
            bucket = tone_buckets[tone]
            selected.extend(bucket[:quota])
            remainders.extend(bucket[quota:])
        if len(selected) < limit:
            remainders.sort(key=lambda row: _stable_key(split, row["tone"], row["text"]))
            selected.extend(remainders[: limit - len(selected)])
        capped.extend(selected[:limit])
    return capped


def _cap_generator_examples(rows: list[dict[str, str]], limit: int | None) -> list[dict[str, str]]:
    if limit is None or len(rows) <= limit:
        return rows
    return sorted(rows, key=lambda row: _stable_key(row["original_text"]))[:limit]


def main() -> None:
    p = argparse.ArgumentParser(description="Prepare manifest-backed training datasets from latest batch + feedback.")
    p.add_argument("--batch-root", type=Path, required=True)
    p.add_argument("--output-dir", type=Path, required=True)
    p.add_argument("--classifier-seed-csv", type=Path, default=Path("data/tone_seed.csv"))
    p.add_argument("--generator-seed-jsonl", type=Path, default=Path("data/generator_train.jsonl"))
    p.add_argument("--feedback-dir", type=Path, default=None)
    p.add_argument("--eval-fraction", type=float, default=0.2)
    p.add_argument("--max-classifier-train-rows", type=int, default=8000)
    p.add_argument("--max-classifier-val-rows", type=int, default=2000)
    p.add_argument("--max-classifier-test-rows", type=int, default=2000)
    p.add_argument("--max-generator-train-examples", type=int, default=2500)
    p.add_argument("--max-generator-eval-examples", type=int, default=500)
    args = p.parse_args()

    base = Path(__file__).resolve().parent
    batch_root = args.batch_root.resolve()
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    batch_manifest_path = batch_root / "manifest.json"
    batch_manifest = _load_json(batch_manifest_path) if batch_manifest_path.exists() else {}
    feedback_rows = _load_feedback_rows(args.feedback_dir.resolve() if args.feedback_dir else None)

    batch_classifier_path = batch_root / "classifier_dataset.csv"
    if batch_classifier_path.exists():
        classifier_seed = _load_classifier_rows(batch_classifier_path, "batch_latest")
        classifier_seed_origin = str(batch_classifier_path)
    else:
        classifier_seed = _load_classifier_rows((base / args.classifier_seed_csv).resolve(), "seed")
        classifier_seed_origin = str((base / args.classifier_seed_csv).resolve())
    classifier_rows, classifier_stats = _build_classifier_rows(classifier_seed, feedback_rows)
    classifier_rows = _cap_classifier_rows(
        classifier_rows,
        train_limit=args.max_classifier_train_rows,
        val_limit=args.max_classifier_val_rows,
        test_limit=args.max_classifier_test_rows,
    )
    classifier_stats["capped_rows"] = len(classifier_rows)
    classifier_path = output_dir / "classifier_tone.csv"
    _write_classifier_csv(classifier_path, classifier_rows)

    batch_generator_train_path = batch_root / "generator_train.jsonl"
    batch_generator_eval_path = batch_root / "generator_val.jsonl"
    if batch_generator_train_path.exists():
        generator_seed = _load_generator_examples(batch_generator_train_path)
        generator_seed_origin = str(batch_generator_train_path)
    else:
        generator_seed = _load_generator_examples((base / args.generator_seed_jsonl).resolve())
        generator_seed_origin = str((base / args.generator_seed_jsonl).resolve())
    generator_examples, generator_stats = _build_generator_examples(generator_seed, feedback_rows)
    if batch_generator_eval_path.exists():
        generator_train = _cap_generator_examples(generator_examples, args.max_generator_train_examples)
        generator_eval = _cap_generator_examples(_load_generator_examples(batch_generator_eval_path), args.max_generator_eval_examples)
        generator_eval_origin = str(batch_generator_eval_path)
    else:
        generator_train, generator_eval = _split_examples(generator_examples, args.eval_fraction)
        generator_train = _cap_generator_examples(generator_train, args.max_generator_train_examples)
        generator_eval = _cap_generator_examples(generator_eval, args.max_generator_eval_examples)
        generator_eval_origin = "split_from_train"
    generator_train_path = output_dir / "generator_train.jsonl"
    generator_eval_path = output_dir / "generator_eval.jsonl"
    _write_generator_jsonl(generator_train_path, generator_train)
    _write_generator_jsonl(generator_eval_path, generator_eval)

    training_manifest = {
        "batch_version": batch_manifest.get("batch_version", "unknown"),
        "created_at": batch_manifest.get("created_at", "unknown"),
        "source_batch_manifest": str(batch_manifest_path),
        "live_feedback_rows_seen": len(feedback_rows),
        "artifacts": {
            "classifier_tone_csv": {
                "train_path": str(classifier_path),
                "label_classes": list(TONE_LABELS),
                "seed_origin": classifier_seed_origin,
                "stats": classifier_stats,
            },
            "generator_rewrites": {
                "train_path": str(generator_train_path),
                "eval_path": str(generator_eval_path),
                "tones": list(TONE_LABELS),
                "seed_origin": generator_seed_origin,
                "eval_origin": generator_eval_origin,
                "stats": {
                    **generator_stats,
                    "train_examples": len(generator_train),
                    "eval_examples": len(generator_eval),
                },
            },
        },
        "limitations": {
            "classifier": "Classifier retraining uses batch/latest when present, but tone balance still depends on the collected labeled corpus and feedback volume.",
            "generator": "Generator retraining uses batch/latest rewrites when present, but user-perceived improvement still depends on richer feedback and a faster serving path.",
        },
    }
    manifest_path = output_dir / "dataset_manifest.json"
    manifest_path.write_text(json.dumps(training_manifest, indent=2), encoding="utf-8")
    print(json.dumps(training_manifest, indent=2))


if __name__ == "__main__":
    main()
