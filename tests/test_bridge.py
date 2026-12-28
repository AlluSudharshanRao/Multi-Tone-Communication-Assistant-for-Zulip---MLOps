import httpx
import pytest
from conftest import load_module
from fastapi.testclient import TestClient

DRAFT = {"message_id": "web-abc", "text": "hey can u fix this?", "message_type": "stream"}

# Loaded once: a second import would register the Prometheus metrics twice.
module = load_module("integrations/zulip-bridge/app.py", "bridge_under_test")


@pytest.fixture
def bridge(monkeypatch, fake_s3):
    module._window.clear()
    monkeypatch.setattr(module, "_MINIO_ACCESS_KEY", "test")
    monkeypatch.setattr(module, "_s3_client", lambda: fake_s3)
    module.upstream = lambda request: httpx.Response(200, json={"message_id": "web-abc", "variants": {}})
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        module.httpx,
        "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(lambda r: module.upstream(r)), **kw),
    )
    module.s3 = fake_s3
    return module


def test_generate_logs_features_but_never_the_text(bridge):
    resp = TestClient(bridge.app).post("/generate", json=DRAFT)
    assert resp.status_code == 200 and resp.json()["message_id"] == "web-abc"
    [key] = bridge.s3.keys("feature_logs/")
    record = bridge.s3.get_json(key)
    assert record["features"]["informal_marker_count"] == 2
    assert record["features"]["has_question_mark"] == 1
    assert DRAFT["text"].encode() not in bridge.s3.objects[key]


def test_generate_survives_generator_and_minio_failures(bridge, monkeypatch):
    def down(request):
        raise httpx.ConnectError("down")

    bridge.upstream = down
    assert TestClient(bridge.app).post("/generate", json=DRAFT).status_code == 502
    assert len(bridge.s3.keys("feature_logs/")) == 1

    bridge.upstream = lambda r: httpx.Response(200, json={})
    monkeypatch.setattr(bridge.s3, "put_object", lambda **_: 1 / 0)
    assert TestClient(bridge.app).post("/generate", json=DRAFT).status_code == 200


@pytest.mark.parametrize("body", [b"not json", b"[1]", b"\xff"])
def test_generate_rejects_malformed_bodies(bridge, body):
    assert TestClient(bridge.app).post("/generate", content=body).status_code == 400


def test_generate_message_id_cannot_escape_the_log_prefix(bridge):
    TestClient(bridge.app).post("/generate", json={**DRAFT, "message_id": "../../feedback/x"})
    [key] = bridge.s3.objects
    assert key.startswith("feature_logs/") and key.count("/") == 2


def test_rate_limit_covers_generate_and_is_separate_for_feedback(bridge, monkeypatch):
    monkeypatch.setattr(bridge, "RATE_PER_MINUTE", 2)
    client = TestClient(bridge.app)
    assert [client.post("/generate", json=DRAFT).status_code for _ in range(3)] == [200, 200, 429]
    feedback = {"message_id": "web-abc", "tone_shown": "formal", "user_action": "selected"}
    assert client.post("/feedback", json=feedback).status_code == 200


def test_token_is_enforced_and_unlocks_per_user_limits(bridge, monkeypatch):
    monkeypatch.setattr(bridge, "RATE_PER_MINUTE", 1)
    client = TestClient(bridge.app)

    # Without a configured token the user header is untrusted, so both calls share one bucket.
    codes = [client.post("/generate", json=DRAFT, headers={"X-Tone-User": u}).status_code for u in "12"]
    assert codes == [200, 429]

    monkeypatch.setattr(bridge, "BRIDGE_API_TOKEN", "secret")
    assert client.post("/generate", json=DRAFT).status_code == 401
    assert client.post("/feedback", json={"message_id": "a", "tone_shown": "formal", "user_action": "selected"}).status_code == 401
    auth = {"Authorization": "Bearer secret"}
    codes = [client.post("/generate", json=DRAFT, headers={**auth, "X-Tone-User": u}).status_code for u in "121"]
    assert codes == [200, 200, 429]


def test_feedback_is_persisted(bridge):
    body = {"message_id": "web-abc", "tone_shown": "formal", "user_action": "edited", "preferred_text": "Hello."}
    assert TestClient(bridge.app).post("/feedback", json=body).status_code == 200
    [key] = bridge.s3.keys("feedback/")
    record = bridge.s3.get_json(key)
    assert (record["message_id"], record["user_action"], record["preferred_text"]) == ("web-abc", "edited", "Hello.")
