import base64
import json
import urllib.request

import pytest

from app.voice.telnyx_voice_provider import (
    TelnyxVoiceProvider,
    TelnyxVoiceProviderError,
)


def provider():
    return TelnyxVoiceProvider(
        api_key="test-secret",
        connection_id="test-connection",
        webhook_url="https://example.invalid/webhooks/telnyx/voice",
    )


def call_data():
    return {
        "provider": "telnyx",
        "call_session_id": "session-123",
        "source_number_e164": "+27821234567",
        "destination_number_e164": "+27829876543",
    }


class FakeResponse:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(
            {"data": {"call_control_id": "telnyx-control-123"}}
        ).encode()


def test_provider_sends_authenticated_call_control_request(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["method"] = request.method
        captured["headers"] = dict(request.header_items())
        captured["body"] = json.loads(request.data.decode())
        captured["timeout"] = timeout
        return FakeResponse()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    result = provider()(call_data())

    assert result == "telnyx-control-123"
    assert captured["url"] == "https://api.telnyx.com/v2/calls"
    assert captured["method"] == "POST"
    assert captured["headers"]["Authorization"] == "Bearer test-secret"
    assert captured["body"]["connection_id"] == "test-connection"
    assert captured["body"]["from"] == "+27821234567"
    assert captured["body"]["to"] == "+27829876543"
    assert captured["body"]["webhook_url"] == (
        "https://example.invalid/webhooks/telnyx/voice"
    )
    assert captured["body"]["webhook_url_method"] == "POST"
    assert base64.b64decode(captured["body"]["client_state"]).decode() == (
        "session-123"
    )
    assert captured["timeout"] == 15.0


def test_provider_rejects_other_provider_without_network_call(monkeypatch):
    def unexpected_call(*args, **kwargs):
        pytest.fail("Network must not be called.")

    monkeypatch.setattr(urllib.request, "urlopen", unexpected_call)
    data = call_data()
    data["provider"] = "another-provider"

    with pytest.raises(TelnyxVoiceProviderError):
        provider()(data)


def test_provider_rejects_invalid_phone_number_without_network_call(monkeypatch):
    def unexpected_call(*args, **kwargs):
        pytest.fail("Network must not be called.")

    monkeypatch.setattr(urllib.request, "urlopen", unexpected_call)
    data = call_data()
    data["destination_number_e164"] = "not-a-number"

    with pytest.raises(TelnyxVoiceProviderError):
        provider()(data)


def test_provider_requires_complete_environment_configuration(monkeypatch):
    for name in (
        "TELNYX_API_KEY",
        "TELNYX_CONNECTION_ID",
        "TELNYX_WEBHOOK_URL",
    ):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(ValueError):
        TelnyxVoiceProvider.from_environment()


def test_provider_rejects_non_https_webhook():
    with pytest.raises(ValueError):
        TelnyxVoiceProvider(
            api_key="secret",
            connection_id="connection",
            webhook_url="http://example.com/webhook",
        )


def test_provider_rejects_response_without_call_control_id(monkeypatch):
    class InvalidResponse(FakeResponse):
        def read(self):
            return b'{"data": {}}'

    monkeypatch.setattr(
        urllib.request, "urlopen", lambda *args, **kwargs: InvalidResponse()
    )

    with pytest.raises(TelnyxVoiceProviderError):
        provider()(call_data())
