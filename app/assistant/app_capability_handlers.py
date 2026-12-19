from __future__ import annotations

from app.assistant.capability import Capability
from app.assistant.execution import CapabilityExecutionResult
from app.universal_app_handler import (
    AppActionRequest,
    AppHandlerError,
    AppHandlerOutcomeUnknown,
    UniversalAppHandler,
)


class AppCapabilityHandlers:
    """Bridge trusted capability requests to registered app adapters."""

    def __init__(self, integration_service, app_handler: UniversalAppHandler):
        if integration_service is None or not isinstance(
            app_handler, UniversalAppHandler
        ):
            raise TypeError("Integration service and app handler are required.")
        self._integrations = integration_service
        self._handler = app_handler

    def whatsapp_send_message(self, request):
        operation = "whatsapp_send_message"

        def failed(message):
            return CapabilityExecutionResult(
                success=False,
                capability=Capability.APP,
                operation=operation,
                business_id=request.business_id,
                error=message,
            )

        if request.capability is not Capability.APP or request.operation != operation:
            return failed("Unsupported app operation.")

        user_id = request.actor_user_id
        if not isinstance(user_id, str) or not user_id.strip():
            return failed("Authenticated user identity is required.")

        if request.integration != "whatsapp_business":
            return failed("WhatsApp Business integration is required.")

        parameters = dict(request.arguments)
        if set(parameters) != {"recipient", "text"}:
            return failed("A recipient and message text are required.")

        connections = self._integrations.list_active_connections(
            provider="whatsapp_business",
            business_id=request.business_id,
            user_id=user_id,
            scope="messages.send",
        )
        if len(connections) != 1:
            return failed(
                "Exactly one active WhatsApp Business sending connection is required."
            )

        connection = connections[0]
        app_request = AppActionRequest(
            provider="whatsapp_business",
            action="send_message",
            scope="messages.send",
            business_id=request.business_id,
            user_id=user_id,
            connection_id=connection.connection_id,
            parameters=parameters,
        )

        try:
            outcome = self._handler.execute(app_request)
        except AppHandlerOutcomeUnknown:
            return failed(
                "WhatsApp delivery status is unknown. Do not retry automatically."
            )
        except AppHandlerError:
            return failed("WhatsApp message could not be sent.")

        return CapabilityExecutionResult(
            success=True,
            capability=Capability.APP,
            operation=operation,
            business_id=request.business_id,
            data=dict(outcome.data),
            provider_reference=outcome.data.get("message_id"),
        )
