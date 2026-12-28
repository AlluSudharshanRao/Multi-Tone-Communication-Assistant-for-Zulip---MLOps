# Pipeline Walkthrough

This document explains the full working pipeline from a user typing a message in Zulip to live inference, feedback capture, retraining, registration, and serving rollout.

## 1. User Request Path

The live request path starts in Zulip. A user writes a draft and clicks `Tone suggestions`. The custom Zulip integration sends that draft to the Zulip bridge, which is the serving entry point for the ML system.

Primary files:

- [integrations/zulip-bridge/app.py](integrations/zulip-bridge/app.py)
- [k8s/integration/zulip-bridge-deployment.yaml](k8s/integration/zulip-bridge-deployment.yaml)
- [serving/generator/app.py](serving/generator/app.py)
- [serving/generator/model.py](serving/generator/model.py)
- [serving/classifier/app.py](serving/classifier/app.py)

```mermaid
flowchart LR
    A["User types draft in Zulip"] --> B["Zulip UI / Tone Suggestions action"]
    B --> C["Zulip Bridge API<br/>integrations/zulip-bridge/app.py"]
    C --> D["Generator Service<br/>serving/generator/app.py"]
    D --> E["Generator Logic<br/>serving/generator/model.py"]
    E --> F["Classifier Service<br/>serving/classifier/app.py"]
    F --> E
    E --> C
    C --> G["Formatted suggestions returned to Zulip"]
    G --> H["User sees formal / friendly / neutral rewrites"]
```

What happens in order:

1. The Zulip bridge validates the request and assigns a `message_id`.
2. The bridge sends the input text to the generator service.
3. The generator produces `formal`, `friendly`, and `neutral` rewrites.
4. The generator uses classifier-backed tone information and internal fallback logic to improve weak outputs.
5. The bridge formats the result into a Zulip-compatible response and returns it to the frontend.
6. The bridge writes a privacy-preserving feature log for the live request into MinIO under `feature_logs/YYYY-MM-DD/` so production drift can be monitored without storing raw message text.

## 2. How The Model Is Picked

The system does not use a single hardcoded model file. Serving uses MLflow-registered model versions behind aliases such as `canary` and `prod`.

Primary files:

- [k8s/training/register-bundle/job.yaml](k8s/training/register-bundle/job.yaml)
- [k8s/training/register-bundle/scripts/register_and_alias_latest.py](k8s/training/register-bundle/scripts/register_and_alias_latest.py)
- [k8s/inference/base/classifier-pytorch.yaml](k8s/inference/base/classifier-pytorch.yaml)
- [k8s/inference/base/generator.yaml](k8s/inference/base/generator.yaml)

Selection flow:

1. Training jobs log model runs and artifacts to MLflow and MinIO.
2. The registration job chooses the latest acceptable model versions.
3. It moves the `canary` alias. `prod` is set here only on a first deployment, when it does not exist yet.
4. Serving deployments use the alias-backed model version.
5. After the canary smoke test and quality gates pass, `prod` moves to the same versions and the prod deployments restart to load them.

## 3. Feedback Capture

Clicking `Use` on a suggestion in the compose UI records feedback: `selected` if it was used as-is, or `edited` together with the edited text if it was changed first. The Zulip server forwards it to the bridge through `POST /feedback`. Bots can post `thumbs_up` and `thumbs_down` to the same route.

Each suggestion request has its own `message_id`, so feedback refers to one specific suggestion.

Primary files:

- [integrations/zulip-bridge/app.py](integrations/zulip-bridge/app.py)
- [k8s/integration/zulip-bridge-deployment.yaml](k8s/integration/zulip-bridge-deployment.yaml)

Feedback fields include:

- `message_id`
- `tone_shown`
- `user_action`
- `correct_tone`
- `preferred_text`

Storage location:

- MinIO bucket: `zulip-rewriter`
- object prefix: `feedback/YYYY-MM-DD/`

In parallel with feedback capture, the bridge also writes live feature-only records for every request:

- MinIO bucket: `zulip-rewriter`
- object prefix: `feature_logs/YYYY-MM-DD/`

Each feature log stores only derived request features such as:

- `word_count`
- `char_count`
- `polite_marker_count`
- `informal_marker_count`
- `has_question_mark`
- `has_exclamation`
- `estimated_formality`

Operational note:

- The bridge exposes Prometheus metrics for feedback and feature-log activity.
- Grafana's `Data Monitoring and Quality` dashboard uses those bridge metrics together with job and pod-health signals from the cluster.

```mermaid
flowchart LR
    A["User gets suggestions in Zulip"] --> B["User selects / edits / rates suggestion"]
    B --> C["Bridge /feedback endpoint"]
    C --> D["MinIO bucket: zulip-rewriter"]
    D --> E["feedback/YYYY-MM-DD/*.json"]
```

## 4. Batch Pipeline

The batch pipeline converts raw data, online activity, and user feedback into a new training dataset.

Primary files:

- [data/batch/batch_pipeline.py](data/batch/batch_pipeline.py)
- [k8s/data/data-batch-job.yaml](k8s/data/data-batch-job.yaml)
- [k8s/data/data-batch-configmap.yaml](k8s/data/data-batch-configmap.yaml)

It writes versioned outputs such as:

- `batch/YYYY-MM-DD/feedback_manifest.json`
- `batch/YYYY-MM-DD/drift_baseline.json`
- `batch/v1_batch_YYYY-MM-DD/train.parquet`
- `batch/v1_batch_YYYY-MM-DD/test.parquet`
- `batch/v1_batch_YYYY-MM-DD/manifest.json`
- `batch/v1_batch_YYYY-MM-DD/drift_baseline.json`

Important behavior:

- `preferred_text` feedback rows are merged into the training set
- feedback summary statistics are computed
- a drift baseline is computed from the selected training corpus and stored in MinIO
- the batch result becomes the input for retraining

## 5. Retrain Trigger

Retraining is policy-driven, not immediate on every feedback event.

Primary files:

- [data/retrain_trigger/retrain_trigger.py](data/retrain_trigger/retrain_trigger.py)
- [k8s/data/retrain-trigger-configmap.yaml](k8s/data/retrain-trigger-configmap.yaml)
- [k8s/data/retrain-trigger-cronjob.yaml](k8s/data/retrain-trigger-cronjob.yaml)

The trigger evaluates:

- new feedback count since last retrain, read directly from `feedback/`
- feedback approval rate over the last 7 days, once there are at least 25 entries
- live production drift using `feature_logs/` versus the latest `drift_baseline.json`

The approval-rate and drift conditions stay quiet for 7 days after a retrain (`RETRAIN_COOLDOWN_DAYS`), because their windows still contain traffic from before it.

If thresholds are met, it writes:

- `triggers/YYYY-MM-DD/trigger_<timestamp>.json`

Each trigger evaluation also writes a drift report to:

- `drift/evaluations/YYYY-MM-DD/drift_<timestamp>.json`

## 6. Retraining Automation

The main orchestration is handled by GitHub Actions.

Primary workflow:

- [.github/workflows/retrain-on-trigger.yml](.github/workflows/retrain-on-trigger.yml)

The workflow:

1. looks for an unprocessed trigger record
2. reruns the batch pipeline
3. reruns classifier training
4. reruns generator training
5. waits for training completion
6. runs registration
7. rolls canary serving
8. smoke-tests canary
9. moves the `prod` alias and restarts prod serving if gates pass
10. marks the trigger record as processed

## 7. Training And Registration

Training happens in Kubernetes jobs in `ml-training`.

Primary files:

- [k8s/training/classifier-training-job.yaml](k8s/training/classifier-training-job.yaml)
- [k8s/training/generator-training-job.yaml](k8s/training/generator-training-job.yaml)
- [k8s/training/register-bundle/job.yaml](k8s/training/register-bundle/job.yaml)
- [k8s/training/register-bundle/scripts/register_and_alias_latest.py](k8s/training/register-bundle/scripts/register_and_alias_latest.py)

Training jobs:

- read the latest batch dataset from MinIO
- train a new classifier and generator
- log metrics and artifacts to MLflow

The training prep step now prefers:

- `batch/latest/classifier_dataset.csv`
- `batch/latest/generator_train.jsonl`
- `batch/latest/generator_val.jsonl`

It merges feedback on top of those batch artifacts before training, and only falls back to repo seed files if the latest batch exports are missing.

The registration job:

- enforces quality gates
- creates new MLflow model versions
- moves the `canary` alias (and sets `prod` only if it does not exist yet)

## 8. Full Closed Loop

```mermaid
flowchart TD
    A["Feedback in MinIO"] --> B["Batch Pipeline<br/>data/batch/batch_pipeline.py"]
    X["Live feature logs in MinIO"] --> D
    B --> C["Batch dataset + feedback manifest + drift baseline in MinIO"]
    C --> D["Retrain Trigger CronJob<br/>data/retrain_trigger/retrain_trigger.py"]
    D --> E["Trigger record in MinIO<br/>triggers/YYYY-MM-DD/*.json"]
    E --> F["GitHub Actions<br/>retrain-on-trigger.yml"]
    F --> G["Classifier Training Job"]
    F --> H["Generator Training Job"]
    G --> I["MLflow runs + artifacts"]
    H --> I
    I --> J["Register + alias latest"]
    J --> K["Move MLflow canary alias"]
    K --> L["Canary rollout"]
    L --> M["Smoke test"]
    M --> N["Move prod alias and restart prod<br/>if gates pass"]
    N --> O["Future Zulip requests use updated model"]
```

## 9. Full System Architecture

```mermaid
flowchart TB
    subgraph Frontend["Frontend / User Layer"]
        U["Zulip compose UI"]
    end

    subgraph Inference["Live Inference Layer"]
        B["Zulip Bridge"]
        G["Generator Service"]
        C["Classifier Service"]
    end

    subgraph Storage["Shared State / Artifacts"]
        M["MinIO"]
        ML["MLflow"]
    end

    subgraph Data["Data Pipeline"]
        BP["Batch Pipeline"]
        RT["Retrain Trigger"]
    end

    subgraph Train["Training / Registry"]
        CT["Classifier Training Job"]
        GT["Generator Training Job"]
        RG["Register + Alias Job"]
    end

    subgraph Automation["Automation / Deploy"]
        GA["GitHub Actions retrain-on-trigger.yml"]
        SRV["Serving Deployments<br/>staging / canary / prod"]
    end

    U --> B
    B --> G
    G --> C
    C --> G
    G --> B
    B --> U

    B --> M
    BP --> M
    RT --> M
    CT --> M
    GT --> M

    CT --> ML
    GT --> ML
    RG --> ML

    M --> BP
    M --> RT
    ML --> RT
    M --> GA
    GA --> BP
    GA --> CT
    GA --> GT
    GA --> RG
    RG --> SRV
    SRV --> G
    SRV --> C
```

## 10. One-Line Summary

The complete working loop is:

`User draft in Zulip -> bridge -> generator/classifier serving -> suggestions returned -> user feedback stored in MinIO -> batch pipeline builds new dataset -> retrain trigger writes trigger record -> GitHub Actions launches training -> MLflow registration updates aliases -> serving rollout uses the newer model`
