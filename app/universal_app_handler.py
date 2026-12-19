"""Secure dispatch core for real, authorised app integrations."""
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Protocol


class AppHandlerError(RuntimeError):
    """A requested app action cannot safely be performed."""


class AppHandlerOutcomeUnknown(AppHandlerError):
    """The provider may have performed the action, but did not confirm it."""


@dataclass(frozen=True)
class AppActionRequest:
    provider: str
    action: str
    scope: str
    business_id: str
    user_id: str
    connection_id: str
    parameters: Mapping[str, Any]


@dataclass(frozen=True)
class AppActionResult:
    provider: str
    action: str
    data: Mapping[str, Any]


class AppAdapter(Protocol):
    provider: str
    supported_actions: Mapping[str, str]

    def execute(self, request: "AppActionRequest") -> Mapping[str, Any]: ...


class AppAdapterRegistry:
    """Registers only concrete app adapters."""

    def __init__(self) -> None:
        self._adapters: dict[str, AppAdapter] = {}

    def register(self, adapter: AppAdapter) -> None:
        provider = getattr(adapter, "provider", None)
        actions = getattr(adapter, "supported_actions", None)
        if not isinstance(provider, str) or not provider.strip():
            raise ValueError("Adapter provider must be a non-empty string.")
        if not isinstance(actions, Mapping) or not actions:
            raise ValueError("Adapter must declare supported actions.")
        if provider in self._adapters:
            raise ValueError("An adapter is already registered for this provider.")
        if any(
            not isinstance(action, str) or not action.strip()
            or not isinstance(scope, str) or not scope.strip()
            for action, scope in actions.items()
        ):
            raise ValueError("Adapter actions must map to exact permission scopes.")
        self._adapters[provider] = adapter

    def get(self, provider: str) -> AppAdapter | None:
        return self._adapters.get(provider)


class UniversalAppHandler:
    """Dispatches requests only to registered and authorised adapters."""

    def __init__(
        self,
        registry: AppAdapterRegistry,
        authorise: Callable[[str, str, str, str], bool],
    ) -> None:
        self._registry = registry
        self._authorise = authorise

    @classmethod
    def from_integration_service(cls, registry, integration_service):
        def authorise(connection_id, business_id, user_id, scope):
            if integration_service is None:
                return False
            return integration_service.has_permission(
                connection_id=connection_id, business_id=business_id,
                user_id=user_id, scope=scope,
            )
        return cls(registry, authorise)

    def execute(self, request: AppActionRequest) -> AppActionResult:
        if not isinstance(request, AppActionRequest):
            raise AppHandlerError("Invalid app action request.")
        for value in (
            request.provider, request.action, request.scope,
            request.business_id, request.user_id, request.connection_id,
        ):
            if not isinstance(value, str) or not value.strip():
                raise AppHandlerError("Provider, action and scope are required.")
        if not isinstance(request.parameters, Mapping):
            raise AppHandlerError("Action parameters must be an object.")

        adapter = self._registry.get(request.provider)
        if adapter is None:
            raise AppHandlerError("This app is not connected to an available adapter.")
        required_scope = adapter.supported_actions.get(request.action)
        if required_scope is None:
            raise AppHandlerError("This action is not supported by the app adapter.")
        if request.scope != required_scope:
            raise AppHandlerError("Requested permission scope does not match the action.")
        if self._authorise(
            request.connection_id, request.business_id,
            request.user_id, required_scope,
        ) is not True:
            raise AppHandlerError("Permission for this app action is not granted.")

        result = adapter.execute(request)
        if not isinstance(result, Mapping):
            raise AppHandlerError("The app adapter returned an invalid result.")
        return AppActionResult(request.provider, request.action, dict(result))
