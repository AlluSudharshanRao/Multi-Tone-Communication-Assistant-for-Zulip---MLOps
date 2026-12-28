# Results

Run on NYU's Torch cluster in December 2026: one NVIDIA A100 for training, two threads of an Intel Xeon Platinum 8592+ for the speed test.

**What they show**

- **Classifier:** DistilBERT clearly beats TF-IDF at judging formality (0.67 vs 0.56 macro F1) and politeness on Wikipedia (0.87 vs 0.81).
- **New community:** trained on Wikipedia and tested on Stack Exchange, its politeness score falls to 0.64, and its lead over TF-IDF is too small to be sure of.
- **Generator:** LoRA clearly helps only the smallest model (135M), mostly by making it follow the instruction and keep the meaning. On real informal text, success rises from 4% to 9%, which is still low. The larger models show no clear gain there, and the 1.7B model got worse on the AI-written pairs.
- **Serving:** INT8 is 3.3 times faster than PyTorch (5.4 vs 17.8 ms median) with no loss of accuracy.

**Read with care:** the tone judge only accepts clearly formal text, so it marks many reasonable rewrites as failures. The similarity score also misses reversed meanings: one rewrite turned "couldn't have been better" into "could have been better" and scored 0.97.

## Classifier

Macro F1 on human-labelled text. DistilBERT: mean ± standard deviation over 5 seed(s), on NVIDIA A100-SXM4-80GB.

| Test | Sentences | Always commonest | TF-IDF + LR | DistilBERT | DistilBERT gain (95% interval) |
| --- | --- | --- | --- | --- | --- |
| Formality, 3 classes | 1997 | 0.210 | 0.563 | 0.671 ± 0.007 | +0.109 (+0.086 to +0.130) |
| Politeness, same community | 435 | 0.333 | 0.814 | 0.869 ± 0.004 | +0.056 (+0.025 to +0.087) |
| Politeness, new community | 3298 | 0.333 | 0.630 | 0.644 ± 0.008 | +0.014 (-0.001 to +0.029) |

## Generator

`Success` = right tone, meaning kept, and not a copy (see score_rewrites.py). The tone judge is the formality classifier above, so its errors carry over.

### Real informal sentences, rewritten as formal (main result) (n=300)

| System | Success | Right tone | Similarity | Copied |
| --- | --- | --- | --- | --- |
| SmolLM2-1.7B-Instruct base | 0.130 | 0.343 | 0.727 | 0.083 |
| SmolLM2-1.7B-Instruct lora | 0.148 ± 0.013 | 0.341 ± 0.018 | 0.715 ± 0.005 | 0.019 ± 0.004 |
| SmolLM2-135M-Instruct base | 0.037 | 0.367 | 0.463 | 0.067 |
| SmolLM2-135M-Instruct lora | 0.091 ± 0.005 | 0.346 ± 0.005 | 0.726 ± 0.002 | 0.112 ± 0.007 |
| SmolLM2-360M-Instruct base | 0.093 | 0.320 | 0.708 | 0.160 |
| SmolLM2-360M-Instruct lora | 0.108 ± 0.005 | 0.291 ± 0.010 | 0.746 ± 0.001 | 0.059 ± 0.002 |
| copy | 0.000 | 0.010 | 1.000 | 1.000 |

### AI-written test pairs, rewritten as formal (n=218)

| System | Success | Right tone | Similarity | Copied |
| --- | --- | --- | --- | --- |
| SmolLM2-1.7B-Instruct base | 0.885 | 0.972 | 0.831 | 0.005 |
| SmolLM2-1.7B-Instruct lora | 0.807 ± 0.012 | 0.953 ± 0.003 | 0.786 ± 0.001 | 0.000 ± 0.000 |
| SmolLM2-135M-Instruct base | 0.133 | 0.610 | 0.653 | 0.179 |
| SmolLM2-135M-Instruct lora | 0.826 ± 0.014 | 0.948 ± 0.003 | 0.797 ± 0.003 | 0.005 ± 0.000 |
| SmolLM2-360M-Instruct base | 0.656 | 0.867 | 0.866 | 0.188 |
| SmolLM2-360M-Instruct lora | 0.780 ± 0.005 | 0.954 ± 0.000 | 0.787 ± 0.002 | 0.000 ± 0.000 |
| copy | 0.000 | 0.615 | 1.000 | 1.000 |
| reference | 0.794 | 0.968 | 0.776 | 0.000 |

## Serving speed

One sentence at a time, 2 CPU threads on INTEL(R) XEON(R) PLATINUM 8592+, median of 5 rounds of 1997 sentences. Model time only, no network.

| Backend | p50 ms | p95 ms | Macro F1 |
| --- | --- | --- | --- |
| pytorch | 17.8 | 24.9 | 0.664 |
| onnx | 10.8 | 19.3 | 0.664 |
| int8 | 5.4 | 9.2 | 0.666 |
