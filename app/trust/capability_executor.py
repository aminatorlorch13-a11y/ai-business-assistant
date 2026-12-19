from __future__ import annotations

from app.ai.confidence_engine import (
    AssessedCapabilityExecution,
    ConfidenceAssessmentEngine,
)
from app.assistant.capability_router import CapabilityRouter
from app.assistant.execution import (
    CapabilityExecutionRequest,
    CapabilityExecutionResult,
)
from app.identity.tenant import TenantContext
from app.safety.enforcement import SafetyEnforcement
from app.trust.capability_policy import CapabilityPolicy
from app.trust.capability_role_policy import CapabilityRoleOperationPolicy


class CapabilityExecutor:
    """
    Canonical trust boundary for capability execution.

    Execution requires all independent trust boundaries to pass:

    1. authenticated tenant role authorization,
    2. business capability entitlement,
    3. emergency/channel/integration safety,
    4. exact registered capability operation routing.

    It does not:
    - classify user requests,
    - interpret natural language,
    - inspect untrusted AI control fields,
    - determine commercial pricing,
    - select arbitrary Python functions,
    - execute shell/database code,
    - bypass capability registration.
    """

    def __init__(
        self,
        policy: CapabilityPolicy,
        role_policy: CapabilityRoleOperationPolicy,
        router: CapabilityRouter,
        safety_enforcement: SafetyEnforcement,
    ) -> None:
        if not isinstance(policy, CapabilityPolicy):
            raise TypeError("policy must be a CapabilityPolicy.")

        if not isinstance(
            role_policy,
            CapabilityRoleOperationPolicy,
        ):
            raise TypeError(
                "role_policy must be a CapabilityRoleOperationPolicy."
            )

        if not isinstance(router, CapabilityRouter):
            raise TypeError("router must be a CapabilityRouter.")

        if not isinstance(safety_enforcement, SafetyEnforcement):
            raise TypeError(
                "safety_enforcement must be a SafetyEnforcement."
            )

        self._policy = policy
        self._role_policy = role_policy
        self._router = router
        self._safety_enforcement = safety_enforcement
        self._confidence_engine = ConfidenceAssessmentEngine()

    def authorize(
        self,
        request: CapabilityExecutionRequest,
        *,
        tenant: TenantContext,
    ) -> None:
        """Check execution authority and safety without routing an operation."""
        if not isinstance(
            request,
            CapabilityExecutionRequest,
        ):
            raise TypeError(
                "request must be a CapabilityExecutionRequest."
            )

        if not isinstance(tenant, TenantContext):
            raise TypeError(
                "tenant must be a TenantContext."
            )

        if request.business_id != tenant.business_id:
            raise PermissionError(
                "Capability execution is not permitted for this business."
            )

        if (
            request.capability.value == "communication"
            and request.operation in {"gmail_search", "gmail_read", "gmail_send"}
        ):
            if request.integration != "gmail":
                raise PermissionError(
                    "Gmail operations require the Gmail integration."
                )
            if request.actor_user_id != tenant.principal.user_id:
                raise PermissionError(
                    "Gmail operation actor does not match the authenticated user."
                )

        if (
            request.capability.value == "app"
            and request.operation == "whatsapp_send_message"
        ):
            if request.integration != "whatsapp_business":
                raise PermissionError(
                    "WhatsApp sends require the WhatsApp Business integration."
                )
            if request.actor_user_id != tenant.principal.user_id:
                raise PermissionError(
                    "WhatsApp actor does not match the authenticated user."
                )

        self._role_policy.require(
            tenant,
            request,
        )

        if not self._policy.allows_capability(request.capability):
            raise PermissionError(
                f"Capability '{request.capability.value}' is not permitted."
            )

        self._safety_enforcement.require_execution_allowed(
            request.business_id
        )

        self._safety_enforcement.require_capability_allowed(
            request.capability.value
        )

        if request.channel is not None:
            self._safety_enforcement.require_channel_allowed(
                request.channel
            )

        if request.integration is not None:
            self._safety_enforcement.require_integration_allowed(
                request.integration
            )

        return None

    def execute(
        self,
        request: CapabilityExecutionRequest,
        *,
        tenant: TenantContext,
    ) -> CapabilityExecutionResult:
        """
        Authorize, safety-check, and route one concrete capability operation.

        Denied requests never reach the capability router.
        """
        self.authorize(request, tenant=tenant)
        return self._execute_authorized(request)

    def _execute_authorized(
        self,
        request: CapabilityExecutionRequest,
    ) -> CapabilityExecutionResult:
        """Route an already-authorized request and validate its result."""
        result = self._router.route(request)

        if not isinstance(result, CapabilityExecutionResult):
            raise TypeError(
                "capability router must return a "
                "CapabilityExecutionResult."
            )

        if result.capability is not request.capability:
            raise ValueError(
                "Capability result does not match the request capability."
            )

        if result.operation != request.operation:
            raise ValueError(
                "Capability result does not match the request operation."
            )

        if result.business_id != request.business_id:
            raise ValueError(
                "Capability result does not belong to the request business."
            )

        return result

    def execute_with_assessment(
        self,
        request: CapabilityExecutionRequest,
        *,
        tenant: TenantContext,
    ) -> AssessedCapabilityExecution:
        """Execute through the same trust boundary and return an evidence-based assessment.

        Authorization denials are reported as BLOCKED and never reach routing.
        Handler verification strings are not accepted as verified receipts.
        """
        try:
            self.authorize(request, tenant=tenant)
        except PermissionError as exc:
            assessment = self._confidence_engine.assess_blocked(
                request,
                str(exc),
            )
            return AssessedCapabilityExecution(
                result=None,
                assessment=assessment,
                error=str(exc),
            )

        result = self._execute_authorized(request)
        assessment = self._confidence_engine.assess_execution(
            request,
            result,
        )
        return AssessedCapabilityExecution(
            result=result,
            assessment=assessment,
        )
