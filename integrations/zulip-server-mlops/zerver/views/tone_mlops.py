"""MLOps tone suggestions: authenticated JSON proxy to zulip-bridge /generate and /feedback.

Copy into a fork of https://github.com/zulip/zulip at the same release as your
docker-zulip image (e.g. 11.6), register in zproject/urls.py (see patches/), and set
TONE_MLOPS_BRIDGE_URL in ZULIP_CUSTOM_SETTINGS (Helm values-secret / production_settings).
Set TONE_MLOPS_BRIDGE_TOKEN as well if the bridge has BRIDGE_API_TOKEN configured.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
import uuid
from typing import Any, Literal

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.utils.translation import gettext as _

from zerver.lib.exceptions import JsonableError
from zerver.lib.response import json_success
from zerver.lib.typed_endpoint import typed_endpoint
from zerver.models import UserProfile

logger = logging.getLogger(__name__)

_MAX_CHARS = 2000

# Cluster-internal bridge URL must not go through HTTP(S)_PROXY (often returns 407).
_bridge_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _bridge_url(endpoint: str) -> str:
    """TONE_MLOPS_BRIDGE_URL points at /generate; the other routes are its siblings."""
    base = str(getattr(settings, "TONE_MLOPS_BRIDGE_URL", "") or "").strip().rstrip("/")
    if not base:
        raise JsonableError(_("Tone suggestions are not configured on this server."))
    return f"{base.removesuffix('/generate')}/{endpoint}"


def _post_to_bridge(
    url: str, payload: dict[str, Any], user_profile: UserProfile, *, timeout: int
) -> bytes:
    headers = {"Content-Type": "application/json", "X-Tone-User": str(user_profile.id)}
    token = str(getattr(settings, "TONE_MLOPS_BRIDGE_TOKEN", "") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers=headers,
        method="POST",
    )
    try:
        with _bridge_opener.open(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", errors="replace")[:800]
        except Exception:
            pass
        if err_body:
            logger.warning(
                "tone_mlops: bridge/generator HTTP %s url=%s body=%s",
                e.code,
                url,
                err_body,
            )
        raise JsonableError(
            _("Tone service returned an error ({code}).").format(code=e.code),
        ) from e
    except (urllib.error.URLError, TimeoutError) as e:
        raise JsonableError(_("Tone service temporarily unavailable.")) from e


@typed_endpoint
def tone_suggestions_backend(
    request: HttpRequest,
    user_profile: UserProfile,
    *,
    content: str,
) -> HttpResponse:
    url = _bridge_url("generate")
    text = (content or "").strip()
    if not text:
        raise JsonableError(_("Message text is empty."))
    if len(text) > _MAX_CHARS:
        text = text[:_MAX_CHARS]

    # Unique per request, so feedback can be tied to the exact suggestion it is about.
    suggestion_id = f"web-{uuid.uuid4().hex}"
    raw = _post_to_bridge(
        url,
        {"message_id": suggestion_id, "text": text, "message_type": "stream"},
        user_profile,
        timeout=120,
    )

    try:
        gen_json: dict[str, Any] = json.loads(raw.decode())
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise JsonableError(_("Invalid response from tone service.")) from e

    gen_json["message_id"] = suggestion_id
    return json_success(request, data={"mlops_tone_response": gen_json})


@typed_endpoint
def tone_feedback_backend(
    request: HttpRequest,
    user_profile: UserProfile,
    *,
    suggestion_id: str,
    tone_shown: Literal["formal", "friendly", "neutral"],
    user_action: Literal["selected", "edited"],
    preferred_text: str | None = None,
) -> HttpResponse:
    """Record which suggestion the user applied. Text is only forwarded when they edited it."""
    url = _bridge_url("feedback")
    payload: dict[str, Any] = {
        "message_id": suggestion_id[:80],
        "tone_shown": tone_shown,
        "user_action": user_action,
    }
    if user_action == "edited":
        text = (preferred_text or "").strip()
        if not text:
            raise JsonableError(_("Message text is empty."))
        payload["preferred_text"] = text[:_MAX_CHARS]

    _post_to_bridge(url, payload, user_profile, timeout=10)
    return json_success(request)
