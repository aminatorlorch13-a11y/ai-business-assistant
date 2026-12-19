import pytest

from app.ai.confidence_assessment import (
    EvidenceOutcome,
    ExecutionStatus,
)
from app.ai.confidence_engine import ConfidenceAssessmentEngine
from app.assistant.capability import Capability
from app.assistant.execution import (
    CapabilityExecutionRequest,
    CapabilityExecutionResult,
)


def make_request():
    return CapabilityExecutionRequest(
        capability=Capability.CONVERSATION,
        operation="respond",
        business_id="business-001",
        arguments={"message": "Hello"},
        reason="Respond to the owner.",
    )


def make_result(*, success=True, verification="handler says verified", error=None):
    return CapabilityExecutionResult(
        success=success,
        capability=Capability.CONVERSATION,
        operation="respond",
        business_id="business-001",
        data={"response": "Hello"},
        verification=verification,
        error=error,
    )


def test_success_is_completed_but_not_claimed_verified():
    assessment = ConfidenceAssessmentEngine().assess_execution(
        make_request(),
        make_result(),
    )

    assert assessment.understanding.outcome is EvidenceOutcome.INSUFFICIENT_EVIDENCE
    assert assessment.knowledge.outcome is EvidenceOutcome.INSUFFICIENT_EVIDENCE
    assert assessment.delivery.outcome is EvidenceOutcome.SUPPORTED
    assert assessment.execution_status is ExecutionStatus.COMPLETED_UNVERIFIED
    assert assessment.execution_receipt is None


def test_handler_verification_text_cannot_create_verified_completion():
    assessment = ConfidenceAssessmentEngine().assess_execution(
        make_request(),
        make_result(verification="verified by handler"),
    )

    assert assessment.execution_status is ExecutionStatus.COMPLETED_UNVERIFIED
    assert assessment.execution_receipt is None


def test_failed_handler_result_is_reported_as_failed():
    result = make_result(success=False, error="Provider unavailable")
    assessment = ConfidenceAssessmentEngine().assess_execution(
        make_request(),
        result,
    )

    assert assessment.delivery.outcome is EvidenceOutcome.CONTRADICTED
    assert assessment.execution_status is ExecutionStatus.FAILED
    assert "Provider unavailable" in assessment.execution_detail


def test_blocked_assessment_does_not_claim_execution():
    assessment = ConfidenceAssessmentEngine().assess_blocked(
        make_request(),
        "Capability not permitted.",
    )

    assert assessment.delivery.outcome is EvidenceOutcome.CONTRADICTED
    assert assessment.execution_status is ExecutionStatus.BLOCKED
    assert assessment.execution_receipt is None


def test_assessment_rejects_result_from_another_business():
    result = CapabilityExecutionResult(
        success=True,
        capability=Capability.CONVERSATION,
        operation="respond",
        business_id="business-999",
    )

    with pytest.raises(ValueError, match="business"):
        ConfidenceAssessmentEngine().assess_execution(make_request(), result)


def test_assessed_execution_requires_result_or_error():
    from app.ai.confidence_engine import AssessedCapabilityExecution

    assessment = ConfidenceAssessmentEngine().assess_blocked(
        make_request(),
        "Denied.",
    )

    with pytest.raises(ValueError, match="requires an error"):
        AssessedCapabilityExecution(
            result=None,
            assessment=assessment,
        )


def test_original_user_message_is_context_not_proof_of_understanding():
    assessment = ConfidenceAssessmentEngine().assess_execution(
        make_request(),
        make_result(),
        original_user_message="Please respond hello.",
    )

    assert assessment.understanding.outcome is EvidenceOutcome.INSUFFICIENT_EVIDENCE
    assert len(assessment.understanding.evidence) == 1
    evidence = assessment.understanding.evidence[0]
    assert evidence.source == "conversation.original_user_message"
    assert evidence.polarity.value == "context"
    assert assessment.knowledge.outcome is EvidenceOutcome.INSUFFICIENT_EVIDENCE


def test_original_user_message_rejects_blank_context():
    with pytest.raises(ValueError, match="original_user_message"):
        ConfidenceAssessmentEngine().assess_execution(
            make_request(),
            make_result(),
            original_user_message=" ",
        )
