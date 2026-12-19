"""Evidence-based confidence and execution assessment models."""

from dataclasses import dataclass
from enum import Enum


class EvidencePolarity(str, Enum):
    SUPPORTS = "supports"
    CONTRADICTS = "contradicts"
    CONTEXT = "context"


class EvidenceOutcome(str, Enum):
    SUPPORTED = "supported"
    PARTIALLY_SUPPORTED = "partially_supported"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    CONTRADICTED = "contradicted"


class ExecutionStatus(str, Enum):
    PROPOSED = "proposed"
    AWAITING_APPROVAL = "awaiting_approval"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    FAILED = "failed"
    COMPLETED_UNVERIFIED = "completed_unverified"
    COMPLETED_VERIFIED = "completed_verified"


@dataclass(frozen=True)
class AssessmentEvidence:
    """A traceable observation supplied by a trusted application source."""

    source: str
    detail: str
    polarity: EvidencePolarity = EvidencePolarity.CONTEXT

    def __post_init__(self) -> None:
        if not isinstance(self.source, str) or not self.source.strip():
            raise ValueError("Evidence source must be a non-empty string.")
        if not isinstance(self.detail, str) or not self.detail.strip():
            raise ValueError("Evidence detail must be a non-empty string.")
        if not isinstance(self.polarity, EvidencePolarity):
            raise TypeError("polarity must be an EvidencePolarity.")


def _derive_outcome(
    evidence: tuple[AssessmentEvidence, ...],
) -> EvidenceOutcome:
    supports = any(item.polarity is EvidencePolarity.SUPPORTS for item in evidence)
    contradicts = any(
        item.polarity is EvidencePolarity.CONTRADICTS for item in evidence
    )

    if supports and contradicts:
        return EvidenceOutcome.PARTIALLY_SUPPORTED
    if supports:
        return EvidenceOutcome.SUPPORTED
    if contradicts:
        return EvidenceOutcome.CONTRADICTED
    return EvidenceOutcome.INSUFFICIENT_EVIDENCE


@dataclass(frozen=True)
class EvidenceAssessment:
    """Qualitative assessment derived from explicitly supplied evidence."""

    outcome: EvidenceOutcome
    explanation: str
    evidence: tuple[AssessmentEvidence, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.outcome, EvidenceOutcome):
            raise TypeError("outcome must be an EvidenceOutcome.")
        if not isinstance(self.explanation, str) or not self.explanation.strip():
            raise ValueError("explanation must be a non-empty string.")
        if not isinstance(self.evidence, tuple):
            raise TypeError("evidence must be a tuple.")
        if any(not isinstance(item, AssessmentEvidence) for item in self.evidence):
            raise TypeError("evidence must contain AssessmentEvidence objects.")
        expected = _derive_outcome(self.evidence)
        if self.outcome is not expected:
            raise ValueError(
                "Assessment outcome must match the supplied evidence."
            )

    @classmethod
    def from_evidence(
        cls,
        evidence: tuple[AssessmentEvidence, ...],
        explanation: str,
    ) -> "EvidenceAssessment":
        """Derive a qualitative outcome without inventing numerical scores."""
        if not isinstance(evidence, tuple):
            raise TypeError("evidence must be a tuple.")
        if any(not isinstance(item, AssessmentEvidence) for item in evidence):
            raise TypeError("evidence must contain AssessmentEvidence objects.")

        return cls(
            outcome=_derive_outcome(evidence),
            explanation=explanation,
            evidence=evidence,
        )


@dataclass(frozen=True)
class VerifiedExecutionReceipt:
    """Execution result and verification details supplied by a trusted adapter.

    This data structure does not authenticate its creator. Runtime integration
    must ensure that only the trusted execution boundary supplies these receipts.
    """

    operation_id: str
    evidence_source: str
    result_detail: str
    verification_detail: str

    def __post_init__(self) -> None:
        for name in (
            "operation_id",
            "evidence_source",
            "result_detail",
            "verification_detail",
        ):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string.")


@dataclass(frozen=True)
class ConfidenceAssessment:
    """Independent assessments of understanding, knowledge and delivery.

    Execution status is recorded separately. This model does not authorize,
    execute or verify operations; callers must supply evidence-backed facts.
    """

    understanding: EvidenceAssessment
    knowledge: EvidenceAssessment
    delivery: EvidenceAssessment
    execution_status: ExecutionStatus
    execution_detail: str
    execution_receipt: VerifiedExecutionReceipt | None = None

    def __post_init__(self) -> None:
        for name in ("understanding", "knowledge", "delivery"):
            if not isinstance(getattr(self, name), EvidenceAssessment):
                raise TypeError(f"{name} must be an EvidenceAssessment.")

        if not isinstance(self.execution_status, ExecutionStatus):
            raise TypeError("execution_status must be an ExecutionStatus.")

        if (
            not isinstance(self.execution_detail, str)
            or not self.execution_detail.strip()
        ):
            raise ValueError("execution_detail must be a non-empty string.")

        if self.execution_receipt is not None and not isinstance(
            self.execution_receipt, VerifiedExecutionReceipt
        ):
            raise TypeError(
                "execution_receipt must be a VerifiedExecutionReceipt or None."
            )

        if self.execution_status is ExecutionStatus.COMPLETED_VERIFIED:
            if self.execution_receipt is None:
                raise ValueError(
                    "Verified completion requires a verified execution receipt."
                )
        elif self.execution_receipt is not None:
            raise ValueError(
                "An execution receipt is only valid with COMPLETED_VERIFIED."
            )
