import copy

import pytest
import yaml
from conftest import REPO, load_module

env_overrides = load_module("training_proj15-main/training/env_overrides.py", "env_overrides_under_test")
CONFIGS = REPO / "training_proj15-main/training/configs"
JOBS = {
    "candidate_tone_distilbert.yaml": "k8s/training/classifier-training-job.yaml",
    "llm_generator_small.yaml": "k8s/training/generator-training-job.yaml",
}


def config(name):
    return yaml.safe_load((CONFIGS / name).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in env_overrides._OVERRIDES:
        monkeypatch.delenv(name, raising=False)


def test_overrides_apply(monkeypatch):
    monkeypatch.setenv("NUM_EPOCHS", "7")
    monkeypatch.setenv("BATCH_SIZE", "16")
    monkeypatch.setenv("LEARNING_RATE", "2e-5")
    params = env_overrides.apply_env_overrides(config("candidate_tone_distilbert.yaml"))["model"]["params"]
    assert (params["num_epochs"], params["batch_size"], params["learning_rate"]) == (7.0, 16, 2e-5)
    training = env_overrides.apply_env_overrides(config("llm_generator_small.yaml"))["training"]
    assert (training["num_train_epochs"], training["per_device_train_batch_size"]) == (7.0, 16)


@pytest.mark.parametrize("name", sorted(p.name for p in CONFIGS.glob("*.yaml")))
def test_unset_or_blank_env_changes_nothing(monkeypatch, name):
    cfg = config(name)
    monkeypatch.setenv("NUM_EPOCHS", " ")
    assert env_overrides.apply_env_overrides(copy.deepcopy(cfg)) == cfg


def test_sklearn_configs_ignore_env(monkeypatch):
    monkeypatch.setenv("BATCH_SIZE", "16")
    cfg = config("candidate_tone_logistic.yaml")
    assert env_overrides.apply_env_overrides(copy.deepcopy(cfg)) == cfg


@pytest.mark.parametrize("name", JOBS)
def test_job_values_match_the_yaml_config(monkeypatch, name):
    """The env vars were ignored for months; honouring them must not silently change training."""
    job = yaml.safe_load((REPO / JOBS[name]).read_text(encoding="utf-8"))
    env = {e["name"]: e.get("value") for e in job["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert "F1_THRESHOLD" not in env
    for key in env_overrides._OVERRIDES:
        if env.get(key):
            monkeypatch.setenv(key, env[key])
    cfg = config(name)
    assert env_overrides.apply_env_overrides(copy.deepcopy(cfg)) == cfg


def test_k8s_copies_match_their_sources():
    sync = load_module("k8s/scripts/sync_embedded_code.py", "sync_under_test")
    stale = [str(p) for p, text in sync.expected().items() if not p.exists() or sync._read(p) != text]
    assert not stale, "run: python k8s/scripts/sync_embedded_code.py"


def test_embedded_configmaps_round_trip():
    sync = load_module("k8s/scripts/sync_embedded_code.py", "sync_under_test")
    for src, dst in sync.CONFIGMAPS.items():
        data = yaml.safe_load((REPO / dst).read_text(encoding="utf-8"))["data"]
        assert data[src.rsplit("/", 1)[1]] == sync._read(REPO / src).rstrip("\n") + "\n"


def test_refusals_fall_back_to_a_rule_based_rewrite():
    model = load_module("k8s/inference/base/generator-model.py", "generator_model_under_test")
    raw = {t: {"text": "As an AI, I cannot rewrite this message.", "tone_latency_ms": 1.0} for t in model.TONES}
    variants, diagnostics = model._finalize_variants("please send the report today", raw)
    assert diagnostics["request_path"] == "all_fallback"
    assert all(v["fallback_reason"] == "refusal_style" for v in variants.values())
