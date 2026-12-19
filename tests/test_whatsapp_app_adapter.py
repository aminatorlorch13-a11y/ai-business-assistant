import pytest

from app.assistant.whatsapp_app_adapter import WhatsAppAppAdapter
from app.universal_app_handler import (
    AppActionRequest, AppHandlerError, AppHandlerOutcomeUnknown,
)
from app.whatsapp.provider import (
    WhatsAppProvider, WhatsAppProviderError,
    WhatsAppProviderOutcomeUnknown,
)


class Provider(WhatsAppProvider):
    def __init__(self, outcome="success"):
        self.outcome = outcome
        self.calls = []

    def send_text(self, provider_account_id, recipient, text):
        self.calls.append((provider_account_id, recipient, text))
        if self.outcome == "unknown":
            raise WhatsAppProviderOutcomeUnknown("timeout")
        if self.outcome == "failed":
            raise WhatsAppProviderError("rejected")
        return "wamid-confirmed-123"


def request():
    return AppActionRequest(
        provider="whatsapp_business",
        action="send_message",
        scope="messages.send",
        business_id="business-1",
        user_id="owner-1",
        connection_id="connection-1",
        parameters={"recipient": "+27820000000", "text": "Hello"},
    )


def adapter(provider):
    return WhatsAppAppAdapter(
        provider_factory=lambda _: provider,
        verified_account_id=lambda _: "123456789",
    )


def test_confirmed_send_returns_provider_message_id():
    provider = Provider()
    result = adapter(provider).execute(request())
    assert result == {
        "message_id": "wamid-confirmed-123",
        "status": "accepted",
    }
    assert len(provider.calls) == 1


def test_unknown_delivery_is_not_reported_as_failure_or_retried():
    provider = Provider("unknown")
    with pytest.raises(AppHandlerOutcomeUnknown, match="Do not retry"):
        adapter(provider).execute(request())
    assert len(provider.calls) == 1


def test_definite_provider_failure_is_reported():
    provider = Provider("failed")
    with pytest.raises(AppHandlerError, match="delivery failed"):
        adapter(provider).execute(request())
    assert len(provider.calls) == 1


def test_unverified_account_blocks_send():
    provider = Provider()
    app = WhatsAppAppAdapter(
        provider_factory=lambda _: provider,
        verified_account_id=lambda _: "",
    )
    with pytest.raises(AppHandlerError, match="Verified WhatsApp account"):
        app.execute(request())
    assert provider.calls == []


def test_wrong_scope_blocks_send():
    provider = Provider()
    with pytest.raises(AppHandlerError, match="permission"):
        adapter(provider).execute(
            AppActionRequest(
                **{**request().__dict__, "scope": "messages.read"}
            )
        )
    assert provider.calls == []
