"""Live evidence-based confidence assessment for trusted execution."""

from dataclasses import dataclass

from app.ai.confidence_assessment import (
    AssessmentEvidence,
    ConfidenceAssessment,
    EvidenceAssessment,
    EvidencePolarity,
    ExecutionStatus,
)
from app.assistant.execution import (
    CapabilityExecutionRequest,
    CapabilityExecutionResult,
)


@dataclass(frozen=True)
class AssessedCapabilityExecution:
    """Execution result paired with its evidence-based confidence assessment."""

    result: CapabilityExecutionResult | None
    assessment: ConfidenceAssessment
    error: str | None = None

    def __post_init__(self) -> None:
        if self.result is not None and not isinstance(
            self.result,
            CapabilityExecutionResult,
        ):
            raise TypeError("result must be a CapabilityExecutionResult or None.")

        if not isinstance(self.assessment, ConfidenceAssessment):
            raise TypeError("assessment must be a ConfidenceAssessment.")

        if self.error is not None:
            if not isinstance(self.error, str) or not self.error.strip():
                raise ValueError("error must be a non-empty string or None.")

        if self.result is None and self.error is None:
            raise ValueError("A missing execution result requires an error.")

        if self.result is not None and self.error is not None:
            raise ValueError("A returned execution result cannot contain an error.")


class ConfidenceAssessmentEngine:
    """Derive confidence from structured requests and trusted executor results.

    This engine deliberately does not interpret handler verification strings as
    authenticated proof. Verified completion requires a separate trusted,
    operation-specific verification integration.
    """

    @staticmethod
    def _unassessed_dimensions(
        original_user_message: str | None = None,
    ) -> tuple[EvidenceAssessment, EvidenceAssessment]:
        if original_user_message is not None:
            if not isinstance(original_user_message, str) or not original_user_message.strip():
                raise ValueError("original_user_message must be non-empty when provided.")
            understanding_evidence = (
                AssessmentEvidence(
                    source="conversation.original_user_message",
                    detail=(
                        "The original user instruction was supplied as comparison "
                        "context. No trusted semantic matcher has verified that "
                        "the AI proposal accurately represents it."
                    ),
                    polarity=EvidencePolarity.CONTEXT,
                ),
            )
            understanding_detail = (
                "Original user instruction is available as context, but proposal "
                "alignment has not been independently verified."
            )
        else:
            understanding_evidence = ()
            understanding_detail = (
                "The structured operation is available, but the original user "
                "intent was not supplied for comparison."
            )

        understanding = EvidenceAssessment.from_evidence(
            understanding_evidence,
            understanding_detail,
        )
        knowledge = EvidenceAssessment.from_evidence(
            (),
            "No attributable factual sources were supplied to this assessment.",
        )
        return understanding, knowledge

    @staticmethod
    def _assess_pre_execution(
        request: CapabilityExecutionRequest,
        reason: str,
        status: ExecutionStatus,
        original_user_message: str | None = None,
    ) -> ConfidenceAssessment:
        if not isinstance(request, CapabilityExecutionRequest):
            raise TypeError("request must be a CapabilityExecutionRequest.")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("A non-empty reason is required.")

        understanding, knowledge = (
            ConfidenceAssessmentEngine._unassessed_dimensions(original_user_message)
        )
        delivery = EvidenceAssessment.from_evidence(
            (),
            "No operation has been executed; delivery is not yet established.",
        )
        return ConfidenceAssessment(
            understanding=understanding,
            knowledge=knowledge,
            delivery=delivery,
            execution_status=status,
            execution_detail=reason.strip(),
        )

    def assess_proposed(
        self,
        request: CapabilityExecutionRequest,
        reason: str,
        *,
        original_user_message: str | None = None,
    ) -> ConfidenceAssessment:
        return self._assess_pre_execution(
            request,
            reason,
            ExecutionStatus.PROPOSED,
            original_user_message,
        )

    def assess_awaiting_approval(
        self,
        request: CapabilityExecutionRequest,
        reason: str,
        *,
        original_user_message: str | None = None,
    ) -> ConfidenceAssessment:
        return self._assess_pre_execution(
            request,
            reason,
            ExecutionStatus.AWAITING_APPROVAL,
            original_user_message,
        )

    def assess_execution(
        self,
        request: CapabilityExecutionRequest,
        result: CapabilityExecutionResult,
        *,
        original_user_message: str | None = None,
    ) -> ConfidenceAssessment:
        if not isinstance(request, CapabilityExecutionRequest):
            raise TypeError("request must be a CapabilityExecutionRequest.")
        if not isinstance(result, CapabilityExecutionResult):
            raise TypeError("result must be a CapabilityExecutionResult.")

        if result.capability is not request.capability:
            raise ValueError("Execution result capability does not match request.")
        if result.operation != request.operation:
            raise ValueError("Execution result operation does not match request.")
        if result.business_id != request.business_id:
            raise ValueError("Execution result business does not match request.")

        understanding, knowledge = self._unassessed_dimensions(original_user_message)

        if result.success:
            delivery_evidence = (
                AssessmentEvidence(
                    source="trusted_capability_executor",
                    detail=(
                        "Tenant, role, entitlement, safety and routing checks "
                        "passed, and the operation handler returned success. "
                        "The real-world effect has not been independently verified."
                    ),
                    polarity=EvidencePolarity.SUPPORTS,
                ),
            )
            status = ExecutionStatus.COMPLETED_UNVERIFIED
            detail = (
                "The operation handler returned success. Its real-world "
                "effect has not been independently verified."
            )
        else:
            delivery_evidence = (
                AssessmentEvidence(
                    source="trusted_capability_executor",
                    detail=(
                        "The operation handler returned a failure: "
                        f"{result.error}"
                    ),
                    polarity=EvidencePolarity.CONTRADICTS,
                ),
            )
            status = ExecutionStatus.FAILED
            detail = f"The operation handler reported failure: {result.error}"

        delivery = EvidenceAssessment.from_evidence(
            delivery_evidence,
            "Delivery assessment is limited to the observed executor result.",
        )

        return ConfidenceAssessment(
            understanding=understanding,
            knowledge=knowledge,
            delivery=delivery,
            execution_status=status,
            execution_detail=detail,
        )

    def assess_blocked(
        self,
        request: CapabilityExecutionRequest,
        reason: str,
        *,
        original_user_message: str | None = None,
    ) -> ConfidenceAssessment:
        if not isinstance(request, CapabilityExecutionRequest):
            raise TypeError("request must be a CapabilityExecutionRequest.")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("A non-empty blocking reason is required.")

        understanding, knowledge = self._unassessed_dimensions(original_user_message)
        delivery = EvidenceAssessment.from_evidence(
            (
                AssessmentEvidence(
                    source="trusted_capability_executor",
                    detail=f"Execution was denied before routing: {reason.strip()}",
                    polarity=EvidencePolarity.CONTRADICTS,
                ),
            ),
            "The trusted executor denied the operation before routing.",
        )

        return ConfidenceAssessment(
            understanding=understanding,
            knowledge=knowledge,
            delivery=delivery,
            execution_status=ExecutionStatus.BLOCKED,
            execution_detail=f"Execution was blocked: {reason.strip()}",
        )
