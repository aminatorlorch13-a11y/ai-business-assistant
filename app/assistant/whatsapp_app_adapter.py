from __future__ import annotations

from collections.abc import Callable, Mapping
from app.universal_app_handler import AppActionRequest, AppHandlerError, AppHandlerOutcomeUnknown
from app.whatsapp.provider import WhatsAppProvider, WhatsAppProviderOutcomeUnknown


class WhatsAppAppAdapter:
    provider = "whatsapp_business"
    supported_actions = {"send_message": "messages.send"}

    def __init__(
        self,
        provider_factory: Callable[[AppActionRequest], WhatsAppProvider],
        verified_account_id: Callable[[AppActionRequest], str],
    ) -> None:
        if not callable(provider_factory) or not callable(verified_account_id):
            raise TypeError("Trusted WhatsApp factories are required.")
        self._provider_factory = provider_factory
        self._verified_account_id = verified_account_id

    def execute(self, request: AppActionRequest) -> Mapping[str, object]:
        if request.provider != self.provider or request.action != "send_message":
            raise AppHandlerError("Unsupported WhatsApp action.")
        if request.scope != "messages.send":
            raise AppHandlerError("WhatsApp send permission is required.")

        params = request.parameters
        if set(params) != {"recipient", "text"}:
            raise AppHandlerError("Recipient and message text are required.")

        recipient = params["recipient"]
        message = params["text"]
        if not isinstance(recipient, str) or not isinstance(message, str):
            raise AppHandlerError("Recipient and message must be text.")
        if not recipient.strip() or not message.strip():
            raise AppHandlerError("Recipient and message cannot be empty.")

        account_id = self._verified_account_id(request)
        if not isinstance(account_id, str) or not account_id.isdigit():
            raise AppHandlerError("Verified WhatsApp account is unavailable.")

        provider = self._provider_factory(request)
        if not isinstance(provider, WhatsAppProvider):
            raise AppHandlerError("WhatsApp provider is unavailable.")

        try:
            message_id = provider.send_text(account_id, recipient, message)
        except WhatsAppProviderOutcomeUnknown as exc:
            raise AppHandlerOutcomeUnknown(
                "WhatsApp delivery status is unknown. Do not retry automatically."
            ) from exc
        except Exception as exc:
            raise AppHandlerError("WhatsApp delivery failed.") from exc

        if not isinstance(message_id, str) or not message_id.strip():
            raise AppHandlerError("WhatsApp delivery was not confirmed.")
        return {"message_id": message_id, "status": "accepted"}
