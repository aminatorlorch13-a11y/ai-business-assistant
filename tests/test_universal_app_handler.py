import pytest

from app.universal_app_handler import (
    AppActionRequest, AppAdapterRegistry, AppHandlerError,
    UniversalAppHandler,
)


class ExampleAdapter:
    provider = "example"
    supported_actions = {"read": "example.read"}

    def __init__(self):
        self.calls = []

    def execute(self, request):
        self.calls.append(request)
        return {"status": "completed"}


def request(**changes):
    values = dict(
        provider="example", action="read", scope="example.read",
        business_id="business-1", user_id="owner-1",
        connection_id="connection-1", parameters={"item": "notes"},
    )
    values.update(changes)
    return AppActionRequest(**values)


def setup(allowed=True):
    registry = AppAdapterRegistry()
    adapter = ExampleAdapter()
    registry.register(adapter)
    checks = []
    def authorise(connection_id, business_id, user_id, scope):
        checks.append((connection_id, business_id, user_id, scope))
        return allowed
    return UniversalAppHandler(registry, authorise), adapter, checks


def test_authorised_action_dispatches_with_tenant_identity():
    handler, adapter, checks = setup()
    result = handler.execute(request())
    assert result.data == {"status": "completed"}
    assert len(adapter.calls) == 1
    assert checks == [("connection-1", "business-1", "owner-1", "example.read")]


def test_denied_permission_blocks_execution():
    handler, adapter, _ = setup(False)
    with pytest.raises(AppHandlerError, match="Permission"):
        handler.execute(request())
    assert adapter.calls == []


def test_scope_mismatch_blocks_execution():
    handler, adapter, _ = setup()
    with pytest.raises(AppHandlerError, match="scope"):
        handler.execute(request(scope="example.write"))
    assert adapter.calls == []


def test_unsupported_action_blocks_execution():
    handler, adapter, _ = setup()
    with pytest.raises(AppHandlerError, match="not supported"):
        handler.execute(request(action="delete"))
    assert adapter.calls == []


def test_missing_adapter_blocks_execution():
    handler, _, _ = setup()
    with pytest.raises(AppHandlerError, match="not connected"):
        handler.execute(request(provider="missing"))


def test_missing_tenant_identity_blocks_execution():
    handler, adapter, _ = setup()
    with pytest.raises(AppHandlerError, match="required"):
        handler.execute(request(user_id=""))
    assert adapter.calls == []
