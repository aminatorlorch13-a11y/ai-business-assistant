import pytest

from app.ai.confidence_assessment import (
    AssessmentEvidence,
    ConfidenceAssessment,
    EvidenceAssessment,
    EvidenceOutcome,
    EvidencePolarity,
    ExecutionStatus,
    VerifiedExecutionReceipt,
)


def evidence(polarity):
    return AssessmentEvidence(
        source="trusted_test_source",
        detail="A concrete observed fact.",
        polarity=polarity,
    )


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        ((), EvidenceOutcome.INSUFFICIENT_EVIDENCE),
        ((evidence(EvidencePolarity.CONTEXT),), EvidenceOutcome.INSUFFICIENT_EVIDENCE),
        ((evidence(EvidencePolarity.SUPPORTS),), EvidenceOutcome.SUPPORTED),
        ((evidence(EvidencePolarity.CONTRADICTS),), EvidenceOutcome.CONTRADICTED),
        (
            (
                evidence(EvidencePolarity.SUPPORTS),
                evidence(EvidencePolarity.CONTRADICTS),
            ),
            EvidenceOutcome.PARTIALLY_SUPPORTED,
        ),
    ],
)
def test_outcome_is_derived_from_explicit_evidence(items, expected):
    assessment = EvidenceAssessment.from_evidence(
        items,
        "Assessment based on supplied observations.",
    )
    assert assessment.outcome is expected
    assert assessment.evidence == items


def test_confidence_dimensions_remain_independent():
    understanding = EvidenceAssessment.from_evidence(
        (evidence(EvidencePolarity.SUPPORTS),),
        "The request is clear.",
    )
    knowledge = EvidenceAssessment.from_evidence(
        (),
        "No factual source was supplied.",
    )
    delivery = EvidenceAssessment.from_evidence(
        (evidence(EvidencePolarity.CONTRADICTS),),
        "A required integration is unavailable.",
    )

    result = ConfidenceAssessment(
        understanding=understanding,
        knowledge=knowledge,
        delivery=delivery,
        execution_status=ExecutionStatus.BLOCKED,
        execution_detail="Execution is blocked by the unavailable integration.",
    )

    assert result.understanding.outcome is EvidenceOutcome.SUPPORTED
    assert result.knowledge.outcome is EvidenceOutcome.INSUFFICIENT_EVIDENCE
    assert result.delivery.outcome is EvidenceOutcome.CONTRADICTED
    assert result.execution_status is ExecutionStatus.BLOCKED


def test_execution_status_does_not_imply_completion():
    assessment = EvidenceAssessment.from_evidence(
        (),
        "There is not enough evidence yet.",
    )
    result = ConfidenceAssessment(
        understanding=assessment,
        knowledge=assessment,
        delivery=assessment,
        execution_status=ExecutionStatus.PROPOSED,
        execution_detail="The operation has only been proposed.",
    )
    assert result.execution_status is ExecutionStatus.PROPOSED


def test_verified_completion_requires_execution_receipt():
    assessment = EvidenceAssessment.from_evidence(
        (),
        "No supporting evidence.",
    )
    with pytest.raises(ValueError, match="execution receipt"):
        ConfidenceAssessment(
            understanding=assessment,
            knowledge=assessment,
            delivery=assessment,
            execution_status=ExecutionStatus.COMPLETED_VERIFIED,
            execution_detail="Claimed complete.",
        )


def test_verified_completion_accepts_explicit_execution_receipt():
    assessment = EvidenceAssessment.from_evidence(
        (),
        "No additional evidence supplied.",
    )
    receipt = VerifiedExecutionReceipt(
        operation_id="operation-123",
        evidence_source="trusted_test_executor",
        result_detail="The operation returned successfully.",
        verification_detail="The resulting state was independently checked.",
    )
    result = ConfidenceAssessment(
        understanding=assessment,
        knowledge=assessment,
        delivery=assessment,
        execution_status=ExecutionStatus.COMPLETED_VERIFIED,
        execution_detail="The operation completed and was checked.",
        execution_receipt=receipt,
    )
    assert result.execution_receipt is receipt


def test_execution_receipt_is_rejected_for_non_completed_status():
    assessment = EvidenceAssessment.from_evidence(
        (),
        "No additional evidence supplied.",
    )
    receipt = VerifiedExecutionReceipt(
        operation_id="operation-123",
        evidence_source="trusted_test_executor",
        result_detail="The operation returned successfully.",
        verification_detail="The resulting state was independently checked.",
    )
    with pytest.raises(ValueError, match="only valid"):
        ConfidenceAssessment(
            understanding=assessment,
            knowledge=assessment,
            delivery=assessment,
            execution_status=ExecutionStatus.PROPOSED,
            execution_detail="Only proposed.",
            execution_receipt=receipt,
        )


def test_assessment_cannot_claim_outcome_inconsistent_with_evidence():
    with pytest.raises(ValueError, match="must match"):
        EvidenceAssessment(
            outcome=EvidenceOutcome.SUPPORTED,
            explanation="No evidence was supplied.",
            evidence=(),
        )


def test_evidence_rejects_missing_source():
    with pytest.raises(ValueError, match="source"):
        AssessmentEvidence(source=" ", detail="Observed fact.")


def test_evidence_rejects_invalid_polarity():
    with pytest.raises(TypeError, match="polarity"):
        AssessmentEvidence(
            source="trusted_source",
            detail="Observed fact.",
            polarity="supports",
        )
