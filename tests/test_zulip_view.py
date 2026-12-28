"""The Zulip view runs inside a Zulip fork, so the Django/Zulip imports are stubbed here."""

import json
import sys
import types
import urllib.error

import pytest
from conftest import load_module

USER = types.SimpleNamespace(id=42)


class JsonableError(Exception):
    pass


@pytest.fixture
def view(monkeypatch):
    settings = types.SimpleNamespace(TONE_MLOPS_BRIDGE_URL="http://bridge:8090/generate")
    stubs = {
        "django": {},
        "django.conf": {"settings": settings},
        "django.http": {"HttpRequest": object, "HttpResponse": object},
        "django.utils": {},
        "django.utils.translation": {"gettext": lambda s: s},
        "zerver": {},
        "zerver.lib": {},
        "zerver.lib.exceptions": {"JsonableError": JsonableError},
        "zerver.lib.response": {"json_success": lambda request, data=None: data or {}},
        "zerver.lib.typed_endpoint": {"typed_endpoint": lambda f: f},
        "zerver.models": {"UserProfile": object},
    }
    for name, attrs in stubs.items():
        module = types.ModuleType(name)
        module.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, module)
    module = load_module("integrations/zulip-server-mlops/zerver/views/tone_mlops.py", "tone_view_under_test")

    sent = []

    class Opener:
        reply = {"message_id": "from-generator", "variants": {}}

        def open(self, req, timeout):
            if isinstance(self.reply, Exception):
                raise self.reply
            sent.append((req.full_url, json.loads(req.data), dict(req.header_items())))
            body = json.dumps(self.reply).encode()

            class Resp:
                __enter__ = lambda s: s
                __exit__ = lambda s, *a: None
                read = lambda s: body

            return Resp()

    module._bridge_opener = Opener()
    module.sent, module.settings_stub = sent, settings
    return module


def test_each_suggestion_gets_its_own_id_and_returns_it(view):
    ids = [
        view.tone_suggestions_backend(None, USER, content="hi")["mlops_tone_response"]["message_id"] for _ in range(2)
    ]
    assert ids == [payload["message_id"] for _, payload, _ in view.sent]
    assert ids[0] != ids[1]
    assert view.sent[0][0] == "http://bridge:8090/generate"


def test_feedback_goes_to_the_sibling_route(view):
    view.tone_feedback_backend(
        None, USER, suggestion_id="web-1", tone_shown="formal", user_action="edited", preferred_text=" Hello. "
    )
    url, payload, headers = view.sent[0]
    assert url == "http://bridge:8090/feedback"
    assert payload == {
        "message_id": "web-1",
        "tone_shown": "formal",
        "user_action": "edited",
        "preferred_text": "Hello.",
    }
    assert headers["X-tone-user"] == "42" and "Authorization" not in headers


def test_unedited_feedback_never_carries_text(view):
    view.tone_feedback_backend(
        None, USER, suggestion_id="web-1", tone_shown="formal", user_action="selected", preferred_text="leak"
    )
    assert "preferred_text" not in view.sent[0][1]


def test_token_is_sent_when_configured(view):
    view.settings_stub.TONE_MLOPS_BRIDGE_TOKEN = "secret"
    view.tone_suggestions_backend(None, USER, content="hi")
    assert view.sent[0][2]["Authorization"] == "Bearer secret"


@pytest.mark.parametrize("error", [urllib.error.URLError("down"), TimeoutError()])
def test_bridge_outage_is_a_clean_error(view, error):
    view._bridge_opener.reply = error
    with pytest.raises(JsonableError, match="temporarily unavailable"):
        view.tone_suggestions_backend(None, USER, content="hi")


def test_unconfigured_server(view):
    view.settings_stub.TONE_MLOPS_BRIDGE_URL = ""
    with pytest.raises(JsonableError, match="not configured"):
        view.tone_suggestions_backend(None, USER, content="hi")
