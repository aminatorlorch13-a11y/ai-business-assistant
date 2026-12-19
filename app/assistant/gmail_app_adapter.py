"""Universal App Handler adapter for Amination's real Gmail capabilities."""
from collections.abc import Mapping

from app.assistant.capability import Capability
from app.assistant.execution import CapabilityExecutionRequest
from app.assistant.gmail_capability_handlers import GmailCapabilityHandlers
from app.universal_app_handler import AppActionRequest, AppHandlerError


class GmailAppAdapter:
    provider = "gmail"
    supported_actions = {
        "search_messages": "email.read",
        "read_message": "email.read",
    }

    def __init__(self, integration_service) -> None:
        if integration_service is None:
            raise ValueError("Gmail integration service is required.")
        self._integrations = integration_service
        self._handlers = GmailCapabilityHandlers(integration_service)

    def execute(self, request: AppActionRequest) -> Mapping:
        if not isinstance(request, AppActionRequest):
            raise AppHandlerError("Invalid Gmail action request.")

        connections = self._integrations.list_active_connections(
            provider="gmail",
            business_id=request.business_id,
            user_id=request.user_id,
            scope="email.read",
        )
        if len(connections) != 1:
            raise AppHandlerError(
                "Gmail requires exactly one active authorised account."
            )
        if connections[0].connection_id != request.connection_id:
            raise AppHandlerError("Selected Gmail account does not match the request.")

        operation = {
            "search_messages": ("gmail_search", self._handlers.search),
            "read_message": ("gmail_read", self._handlers.read),
        }.get(request.action)
        if operation is None:
            raise AppHandlerError("Unsupported Gmail action.")

        operation_name, handler = operation
        capability_request = CapabilityExecutionRequest(
            capability=Capability.COMMUNICATION,
            operation=operation_name,
            business_id=request.business_id,
            arguments=dict(request.parameters),
            reason="User requested this Gmail action.",
            integration="gmail",
            actor_user_id=request.user_id,
        )
        result = handler(capability_request)
        if result.success is not True or not isinstance(result.data, Mapping):
            raise AppHandlerError(
                result.error or "Gmail action did not complete successfully."
            )
        return result.data
