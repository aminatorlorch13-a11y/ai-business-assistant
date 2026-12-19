import pytest

from app.assistant.capability import Capability
from app.assistant.execution import CapabilityExecutionRequest
from app.assistant.inventio_capability_handlers import InventioCapabilityHandlers


class FakeEvidenceRepository:
    def __init__(self, result=True):
        self.result = result
        self.calls = []

    def verify_integrity(self, business_id, investigation_id, evidence_id):
        self.calls.append((business_id, investigation_id, evidence_id))
        return self.result


def make_request(**overrides):
    values = {
        "capability": Capability.INVENTIO,
        "operation": "verify_evidence_integrity",
        "business_id": "business-1",
        "arguments": {
            "investigation_id": "investigation-1",
            "evidence_id": "evidence-1",
        },
        "reason": "Check recorded evidence integrity",
    }
    values.update(overrides)
    return CapabilityExecutionRequest(**values)


def test_valid_evidence_integrity_returns_success():
    repository = FakeEvidenceRepository(True)
    handler = InventioCapabilityHandlers(repository)

    result = handler.verify_evidence_integrity(make_request())

    assert result.success is True
    assert result.capability is Capability.INVENTIO
    assert result.data["integrity_valid"] is True
    assert repository.calls == [
        ("business-1", "investigation-1", "evidence-1")
    ]


def test_invalid_evidence_integrity_is_reported_without_claiming_validity():
    repository = FakeEvidenceRepository(False)
    handler = InventioCapabilityHandlers(repository)

    result = handler.verify_evidence_integrity(make_request())

    assert result.success is True
    assert result.data["integrity_valid"] is False


@pytest.mark.parametrize("field", ["investigation_id", "evidence_id"])
@pytest.mark.parametrize("value", [None, "", "   ", 123])
def test_missing_or_invalid_identifiers_are_rejected(field, value):
    arguments = {
        "investigation_id": "investigation-1",
        "evidence_id": "evidence-1",
    }
    arguments[field] = value
    handler = InventioCapabilityHandlers(FakeEvidenceRepository())

    with pytest.raises(ValueError, match=f"{field} is required"):
        handler.verify_evidence_integrity(make_request(arguments=arguments))


def test_wrong_capability_is_rejected():
    handler = InventioCapabilityHandlers(FakeEvidenceRepository())
    request = make_request(capability=Capability.MEMORY)

    with pytest.raises(ValueError, match="Incorrect capability"):
        handler.verify_evidence_integrity(request)


def test_unsupported_operation_is_rejected():
    handler = InventioCapabilityHandlers(FakeEvidenceRepository())
    request = make_request(operation="invent_something")

    with pytest.raises(ValueError, match="Unsupported INVENTIO operation"):
        handler.verify_evidence_integrity(request)


def test_repository_without_integrity_verification_is_rejected():
    with pytest.raises(TypeError, match="verify_integrity"):
        InventioCapabilityHandlers(object())
