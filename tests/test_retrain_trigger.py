from datetime import datetime, timedelta, timezone

import pytest
from conftest import load_module

NOW = datetime.now(timezone.utc)


@pytest.fixture
def trigger(monkeypatch, fake_s3):
    module = load_module("data/retrain_trigger/retrain_trigger.py", "retrain_trigger_under_test")
    monkeypatch.setattr(module, "_s3", lambda: fake_s3)
    module.s3 = fake_s3
    return module


def add_feedback(s3, count, action, days_ago=1.0, tag=""):
    at = NOW - timedelta(days=days_ago)
    for i in range(count):
        s3.put_json(
            f"feedback/{at:%Y-%m-%d}/{action}-{days_ago}-{tag}{i}.json",
            {"user_action": action, "created_at": at.isoformat()},
        )


def add_drift(s3, count=30, live=50.0):
    s3.put_json("batch/latest/drift_baseline.json", {"features": {"word_count": {"mean": 10, "std": 5}}})
    for i in range(count):
        s3.put_json(
            f"feature_logs/{NOW:%Y-%m-%d}/{i}.json",
            {"created_at": NOW.isoformat(), "features": {"word_count": live}},
        )


def retrained(s3, days_ago):
    s3.put_json("triggers/last_retrain_watermark.json", {"last_retrain_at": (NOW - timedelta(days=days_ago)).isoformat()})


def run(trigger):
    """Run the job; return the reasons it fired, or None."""
    for key in trigger.s3.keys("triggers/2"):  # names have one-second resolution
        del trigger.s3.objects[key]
    with pytest.raises(SystemExit) as exit_info:
        trigger.main()
    assert exit_info.value.code == 0
    written = trigger.s3.keys("triggers/2")
    return trigger.s3.get_json(written[0])["reasons"] if written else None


def test_counts_live_feedback_without_any_batch_run(trigger, monkeypatch):
    monkeypatch.setattr(trigger, "DATA_TRIGGER_COUNT", 40)
    add_feedback(trigger.s3, 39, "selected")
    assert run(trigger) is None
    add_feedback(trigger.s3, 1, "selected", tag="last")
    assert run(trigger) == ["data"]


def test_all_time_manifest_totals_are_not_summed(trigger):
    for day in range(5):
        date = f"{NOW - timedelta(days=day):%Y-%m-%d}"
        trigger.s3.put_json(f"batch/{date}/feedback_manifest.json", {"feedback_total_entries": 400, "approval_rate": 0.1})
    assert run(trigger) is None


def test_only_feedback_after_the_last_retrain_counts_as_new(trigger, monkeypatch):
    monkeypatch.setattr(trigger, "DATA_TRIGGER_COUNT", 40)
    add_feedback(trigger.s3, 100, "selected", days_ago=5)
    retrained(trigger.s3, days_ago=3)
    assert run(trigger) is None
    add_feedback(trigger.s3, 40, "selected", days_ago=1)
    assert run(trigger) == ["data"]


def test_data_window_reaches_past_the_lookback(trigger, monkeypatch):
    monkeypatch.setattr(trigger, "DATA_TRIGGER_COUNT", 40)
    retrained(trigger.s3, days_ago=60)
    add_feedback(trigger.s3, 40, "selected", days_ago=30)
    assert run(trigger) == ["data"]


def test_quality_needs_enough_samples(trigger):
    add_feedback(trigger.s3, 24, "thumbs_down")
    assert run(trigger) is None
    add_feedback(trigger.s3, 1, "thumbs_down", tag="last")
    assert run(trigger) == ["quality"]


def test_quality_uses_only_recent_feedback(trigger):
    add_feedback(trigger.s3, 100, "thumbs_down", days_ago=20)
    add_feedback(trigger.s3, 30, "thumbs_up")
    assert run(trigger) is None


def test_ignored_and_corrupt_feedback_is_skipped(trigger):
    add_feedback(trigger.s3, 50, "ignored")
    trigger.s3.objects[f"feedback/{NOW:%Y-%m-%d}/bad.json"] = b"{"
    assert run(trigger) is None


def test_drift_fires_once_then_cools_down(trigger):
    add_drift(trigger.s3)
    assert run(trigger) == ["drift"]
    assert run(trigger) is None
    retrained(trigger.s3, days_ago=8)
    assert run(trigger) == ["drift"]


def test_cooldown_does_not_block_the_data_trigger(trigger, monkeypatch):
    monkeypatch.setattr(trigger, "DATA_TRIGGER_COUNT", 40)
    retrained(trigger.s3, days_ago=2)
    add_drift(trigger.s3)
    add_feedback(trigger.s3, 40, "thumbs_down")
    assert run(trigger) == ["data"]


def test_old_objects_are_skipped_without_being_read(trigger):
    trigger.s3.put_json("feature_logs/2020-01-01/a.json", {"created_at": "2020-01-01T00:00:00+00:00"})
    retrained(trigger.s3, days_ago=1)
    trigger.s3.put_json("feedback/2020-01-01/a.json", {"user_action": "selected"})
    run(trigger)
    assert not [k for k in trigger.s3.reads if "2020-01-01" in k]
