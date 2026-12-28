# Multi-Tone Communication Assistant for Zulip

An ML writing assistant built into the Zulip chat app. A user types a draft, clicks `Tone suggestions`, and gets editable `formal`, `friendly` and `neutral` rewrites under the compose box.

This repository contains everything needed to run it end to end on Chameleon Cloud: infrastructure, Kubernetes manifests, training code, serving code and the Zulip integration.

**Models:** DistilBERT tone classifier, SmolLM2-135M generator fine-tuned with LoRA

**Stack:** Kubernetes (k3s), Terraform, Ansible, GitHub Actions, FastAPI, PyTorch, MLflow, MinIO, Prometheus, Grafana

## Results

Measured on a two-node, CPU-only cluster (16 vCPU and about 32 GiB RAM per node) during the course evaluation in April and May 2026:

| What was tested | Result |
| --- | --- |
| Autoscaling under load | The staging classifier service (which runs a lightweight stub model) scaled from 1 to 4 replicas, then back to 1 after the load stopped |
| Stability during evaluation week | Most core services, including Zulip, MLflow, MinIO and production serving, had been up about 5 days 20 hours with no restarts |
| Node usage over five days | CPU averaged under 5% (peak 30%); memory averaged 22-25% (peak 32%) |
| Monitoring | Dashboards showed live traffic, and a test alert reached Alertmanager |

The autoscaling and monitoring checks are written up in [EVIDENCE.md](k8s/platform/observability/EVIDENCE.md).

### Offline model results

Added in December 2026: the same model types, retrained on public, human-labelled data on one NVIDIA A100. These models were not deployed in the app.

| Question | Result |
| --- | --- |
| Does DistilBERT beat a simple baseline at judging formality? | Yes: 0.67 vs 0.56 macro F1 (TF-IDF + logistic regression) |
| Does it carry over to a new community? | Poorly: politeness F1 falls from 0.87 on Wikipedia to 0.64 on Stack Exchange |
| Is INT8 faster on CPU? | Yes: 5.4 ms vs 17.8 ms median, with no loss of F1 |
| Does LoRA improve rewriting? | Clearly only for the smallest model (135M): success on real informal text rises from 4% to 9%, still low |

Full tables, method and limits: [experiments/RESULTS.md](experiments/RESULTS.md).

### Known limits

- Not everything was stable: the data-quality exporter restarted 321 times that week, and two MinIO backup jobs ran out of memory.
- The deployed models themselves were never scored; the offline results above come from separately trained models.
- The retraining and feedback loop was corrected after the evaluation. Those changes are covered by automated tests but have not run on a live cluster.

## Team and my role

This was a four-person course project. I ([@AlluSudharshanRao](https://github.com/AlluSudharshanRao)) was the main contributor to:

- **Infrastructure:** Terraform provisioning and the Ansible setup of the two-node k3s cluster
- **Kubernetes platform:** MLflow, MinIO, Zulip and model-serving deployments, including autoscaling
- **Observability:** Prometheus, Grafana and Alertmanager on the cluster
- **Zulip integration:** the compose-box UI, the server endpoint and the bridge service

Teammates led model serving, model training, and data pipelines and data-quality monitoring.

## What is in this repo

- OpenStack + networking provisioning with Terraform
- Two-node k3s cluster bootstrap with Ansible
- Shared platform services: MLflow, MinIO, Prometheus, Grafana
- Centralized runtime secrets through Sealed Secrets
- Scheduled backups from stateful services into Chameleon object storage
- Zulip deployment through the docker-zulip Helm chart
- Data, training, model registration, and serving workloads
- Zulip bridge and custom Zulip UI integration for tone suggestions
- Offline experiments that measure model quality and serving speed
- Automated tests for the bridge, Zulip view, retraining logic and promotion gates

## Current architecture

- `control-plane` node: public floating IP, cluster admin operations, core platform access
- `worker` node: additional cluster capacity for workloads
- Namespaces:
  - `ml-platform`: MLflow, MinIO
  - `monitoring`: Prometheus, Grafana, Alertmanager
  - `zulip`: Zulip application and its backing services
  - `ml-data`: ingest, batch, and online data services
  - `ml-training`: training jobs and registry jobs
  - `ml-serving`: classifier, generator, bridge, ingress

## End-To-End Architecture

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

High-level request path:

1. User types a draft in Zulip and clicks `Tone suggestions`.
2. The Zulip bridge forwards the draft to the generator service.
3. The generator uses the classifier-backed serving stack to produce `formal`, `friendly`, and `neutral` variants.
4. Suggestions are shown in Zulip.
5. User actions and edits are persisted as feedback in MinIO.
6. Batch and retraining automation use that feedback to build new datasets, train new models, register them in MLflow, and update serving aliases.

Current integrated behavior:

- retraining now prefers `batch/latest/` classifier and generator exports before falling back to local seed files
- the retrain trigger writes drift evaluations and trigger records into MinIO
- new models go to the `canary` alias first; `prod` moves only after the canary smoke test and quality gates pass
- generator serving includes compatibility handling for newer PEFT LoRA metadata so newly registered adapters can still load on the cluster

## Documentation map

- [GETTING_STARTED.md](GETTING_STARTED.md): full bring-up order
- [ARCHITECTURE.md](ARCHITECTURE.md): system layout and runtime flow
- [PIPELINE.md](PIPELINE.md): full user-to-serving-to-feedback-to-retraining walkthrough
- [infra/README.md](infra/README.md): infrastructure entry point
- [k8s/README.md](k8s/README.md): Kubernetes manifest map
- [k8s/training/README.md](k8s/training/README.md): training, retraining, feedback, and registry verification
- [serving/README.md](serving/README.md): serving stack and smoke tests
- [training_proj15-main/README.md](training_proj15-main/README.md): training code and MLflow flow
- [experiments/README.md](experiments/README.md): offline model evaluation on a GPU, without the cluster
- [integrations/README.md](integrations/README.md): Zulip bridge and custom Zulip UI
- [SECURITY.md](SECURITY.md): secrets and public-repo hygiene
- [SAFEGUARDING.md](SAFEGUARDING.md): privacy, fairness and accountability measures

## Bring-up summary

1. Run [run-terraform](infra/run-terraform) to provision OpenStack resources and generate inventory.
2. Run [run-ansible](infra/run-ansible) to bootstrap k3s, runtime secrets, TLS, block storage wiring, platform services, Zulip, ML workloads, and optional object-storage backups.
3. For normal reruns on an existing cluster, use `./infra/run-ansible --skip-pvc-migration`.
4. Use PVC migration only as a one-time storage move or explicit recovery step.
5. Verify data, training, serving, backups, dashboards, and Zulip tone suggestions.

## Important operational notes

- Secrets are not committed. You still need local `terraform.tfvars` and `inventory.ini`. TLS and Zulip secret values are auto-generated by Ansible unless you provide overrides.
- Runtime persistence is block-volume-backed on the control-plane through `/mnt/block/local-path-provisioner`, not root-disk-only ephemeral `local-path`.
- The ML workloads playbook now waits for data jobs, training jobs, serving deployments, bridge rollout, and the registry job.
- The tone generator serving path includes a mounted copy of the current generator logic so cluster behavior matches the repo source.
- Grafana includes a live `Data Monitoring and Quality` dashboard for bridge feedback, feature-log throughput, job health, and pod restarts.
- The bridge feedback panels depend on Prometheus scraping the `zulip-bridge` metrics endpoint, which is enabled in the bridge deployment manifest.
- Self-signed `*.nip.io` certificates are acceptable for demos, but browsers will warn until you trust or replace them.

## Tests

```bash
pip install -r tests/requirements.txt
python -m pytest tests
```

Some code runs from ConfigMaps in `k8s/`. After editing a source file, run `python k8s/scripts/sync_embedded_code.py` to update the copies; CI fails if they differ.

## Operations quick runbook

Normal operator actions:

- clean bring-up: `./infra/run-terraform --action apply --write-inventory` then `./infra/run-ansible`
- safe rerun on an existing cluster: `./infra/run-ansible --skip-pvc-migration`
- inspect cluster health: `kubectl get nodes && kubectl get pods -A`
- inspect platform health: `kubectl get pods,svc,ingress -n ml-platform && kubectl get pods,svc,ingress -n monitoring`
- inspect Zulip and serving health: `kubectl get pods,svc,ingress -n zulip && kubectl get pods,svc -n ml-serving`
- inspect backups: `kubectl get cronjobs,jobs -n zulip && kubectl get cronjobs,jobs -n ml-platform && kubectl get cronjobs,jobs -n monitoring`

Use PVC migration only when you are intentionally moving existing state onto the block-backed path or performing explicit storage recovery. It is not part of the normal rerun path.
