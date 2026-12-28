# Offline experiments

Measures the project's models on public, human-labelled data. No cluster, Zulip, MinIO or MLflow needed: just one GPU, plus a CPU for the speed test.

**[See the results](RESULTS.md)**

## Questions

1. **Does DistilBERT beat a simple baseline at judging tone?** Macro F1 on formality (3 classes) and politeness (2 classes), including text from a community it never saw.
2. **Does LoRA fine-tuning make the small generator better at rewriting?** Before vs after, for three sizes of SmolLM2.
3. **Which serving option is fastest, and does it cost accuracy?** PyTorch vs ONNX Runtime vs INT8, using the real classes in `serving/classifier/`.

## Data

| Dataset | Used for | Labels | Licence |
| --- | --- | --- | --- |
| [Pavlick formality scores](https://huggingface.co/datasets/osyvokon/pavlick-formality-scores) | Formality classifier, real rewrite inputs | Human ratings | CC BY 3.0 |
| [Stanford Politeness Corpus](https://convokit.cornell.edu/documentation/wiki_politeness.html) | Politeness classifier | Human ratings | CC BY 4.0 |
| [Formal-Informal Contrast](https://huggingface.co/datasets/PhillipsLab/formal_informal_contrast) | Generator training pairs | Written as pairs, not human-rated | CC BY 4.0 |
| [SynthSTEL](https://huggingface.co/datasets/StyleDistance/synthstel) (formality rows) | Generator training pairs | Written by GPT-4 | MIT |

`prepare_data.py` downloads these with pinned checksums. The data is not committed. If you publish results, cite the papers listed on each dataset page.

## Limits

- The product's tones are formal, friendly and neutral. No open, human-labelled dataset I found has exactly those, so formality and politeness stand in for them. These results do not measure the "friendly" rewrite.
- The text comes from news, blogs, email, forums and Wikipedia, not workplace chat.
- The generator has only about 760 training pairs, so expect modest gains. It is trained and tested on rewriting informal text as formal only. The reverse was dropped because the "informal" side of the pairs is mostly not informal: the formality classifier agreed for 5% of them.
- Quote the generator's score on the real informal sentences. About 70% of the AI-written inputs already count as formal, so that test set is easy.
- Rewrites are judged by the formality classifier, not by people. Read a sample of `results/generator/scored.csv` yourself before trusting the scores.

## Run on NYU Torch

You need an HPC account and an active allocation (`my_slurm_accounts` lists yours). On Torch:

```bash
git clone <this repo> && cd <this repo>/experiments
bash slurm/submit.sh <slurm account>
```

- This submits three jobs in a row: setup (installs and downloads), GPU, then CPU. To run again without the setup, use `SKIP_SETUP=1 bash slurm/submit.sh <slurm account>`.
- The setup job needs internet access. If it fails because it has none, ask NYU HPC where to run installs.
- If it cannot find the container image, run `ls /share/apps/images` and `export IMAGE=<path>` first.
- Torch cancels jobs that leave the GPU mostly idle. Finished runs are skipped, so just submit again.
- Everything is written to `/scratch/$USER/zulip-tone`. Scratch is deleted after 60 days without use, so copy `results/` somewhere safe.

The results table ends up in `/scratch/$USER/zulip-tone/results/RESULTS.md`.

## Run anywhere else (Colab, Kaggle, your own GPU)

```bash
pip install torch==2.7.1 --index-url https://download.pytorch.org/whl/cu128
pip install -r requirements.txt
python prepare_data.py
python train_classifier.py --task formality --model distilbert --seed 0 --save-model
python train_generator.py
python score_rewrites.py
python benchmark_serving.py
python summarize.py
```

`slurm/gpu.sbatch` and `slurm/cpu.sbatch` list the full set of runs. Add `--limit 20` to the training scripts for a quick check; the summary then warns that the numbers are not real.
