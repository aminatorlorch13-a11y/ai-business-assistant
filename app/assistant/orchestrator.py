from __future__ import annotations

import secrets

from app.ai.confidence_engine import (
    AssessedCapabilityExecution,
    ConfidenceAssessmentEngine,
)
from app.assistant.ai_result import AIResult
from app.assistant.capability import Capability
from app.assistant.capability_confirmation_service import (
    CapabilityConfirmationService,
)
from app.assistant.capability_preparation import CapabilityExecutionPreparer
from app.assistant.conversation import ConversationHistory
from app.assistant.execution import (
    CapabilityExecutionRequest,
    CapabilityExecutionResult,
)
from app.assistant.message import AssistantMessage
from app.assistant.telephone_context import TelephoneConversationContext
from app.assistant.response import AssistantResponse
from app.assistant.speech_context import infer_speech_direction
from app.assistant.structured_processor import StructuredAssistantProcessor
from app.automation.context import AutomationContext
from app.commercial.access import BusinessAccessService
from app.identity.tenant import TenantContext
from app.identity.models import UserRole
from app.models.business import Business
from app.permissions.consent_service import ConsentService
from app.trust.capability_executor import CapabilityExecutor
from app.trust.capability_operation_policy import CapabilityOperationPolicy


class AssistantOrchestrator:
    """
    Canonical application orchestration boundary.

    Structured orchestration boundary:

        StructuredAssistantProcessor -> AIResult
            -> CapabilityExecutionPreparer
            -> trusted confirmation policy
            -> CapabilityExecutor

    AI output never authorizes, confirms, or executes a capability.
    """

    def __init__(
        self,
        business: Business,
        processor: StructuredAssistantProcessor,
        executor: CapabilityExecutor,
        *,
        capability_operation_policy: CapabilityOperationPolicy | None = None,
        capability_preparer: CapabilityExecutionPreparer | None = None,
        confirmation_service: CapabilityConfirmationService | None = None,
        commercial_access: BusinessAccessService | None = None,
        consent_service: ConsentService | None = None,
        owner_attention_service=None,
    ) -> None:
        if not isinstance(business, Business):
            raise TypeError("business must be a Business.")

        if not isinstance(processor, StructuredAssistantProcessor):
            raise TypeError(
                "processor must be a StructuredAssistantProcessor."
            )

        if not isinstance(executor, CapabilityExecutor):
            raise TypeError(
                "executor must be a CapabilityExecutor."
            )

        if not isinstance(
            capability_operation_policy,
            CapabilityOperationPolicy,
        ):
            raise TypeError(
                "capability_operation_policy is required."
            )

        if capability_preparer is not None and not isinstance(
            capability_preparer,
            CapabilityExecutionPreparer,
        ):
            raise TypeError(
                "capability_preparer must be a "
                "CapabilityExecutionPreparer or None."
            )

        if not isinstance(
            confirmation_service,
            CapabilityConfirmationService,
        ):
            raise TypeError(
                "confirmation_service is required."
            )

        if not isinstance(
            commercial_access,
            BusinessAccessService,
        ):
            raise TypeError(
                "commercial_access is required."
            )

        self._business = business
        self._confidence_engine = ConfidenceAssessmentEngine()
        self._processor = processor
        self._executor = executor
        self._capability_operation_policy = capability_operation_policy
        self._capability_preparer = (
            capability_preparer or CapabilityExecutionPreparer()
        )
        self._confirmation_service = confirmation_service
        self._commercial_access = commercial_access
        if consent_service is not None and not isinstance(consent_service, ConsentService):
            raise TypeError("consent_service must be a ConsentService or None.")
        self._consent_service = consent_service
        if owner_attention_service is not None and not callable(
            getattr(owner_attention_service, "build_owner_briefing", None)
        ):
            raise TypeError(
                "owner_attention_service must provide build_owner_briefing()."
            )
        self._owner_attention_service = owner_attention_service

    def generate_greeting(
        self,
        message: AssistantMessage,
        *,
        conversation_history: ConversationHistory | None = None,
        preferred_form_of_address: str | None = None,
    ) -> AIResult:
        """Generate a greeting without preparing or executing capabilities."""
        if not isinstance(message, AssistantMessage):
            raise TypeError("message must be an AssistantMessage.")
        if message.business_id != self._business.business_id:
            raise ValueError("Greeting message belongs to another business.")
        options = {"generation_temperature": 0.95}
        if conversation_history is not None:
            options["conversation_history"] = conversation_history
        if preferred_form_of_address:
            options["preferred_form_of_address"] = preferred_form_of_address
        return self._processor.process(message, **options)

    @staticmethod
    def _is_owner_briefing_request(content: str) -> bool:
        """Recognise direct conversational requests for an owner activity briefing."""
        text = " ".join(content.casefold().split())
        phrases = (
            "brief me",
            "give me a briefing",
            "owner briefing",
            "what did you do",
            "what have you done",
            "what have you completed",
            "what did you leave out",
            "what are you waiting on",
            "what needs my attention",
        )
        return any(phrase in text for phrase in phrases)

    def _owner_briefing_response(self, principal) -> AssistantResponse:
        if principal.role is not UserRole.OWNER:
            text = "Owner briefings are available only to the authenticated business owner."
        elif self._owner_attention_service is None:
            text = (
                "The owner briefing service is not available right now. "
                "I haven't generated a report."
            )
        else:
            report = self._owner_attention_service.build_owner_briefing(
                principal, self._business.business_id,
            )
            sections = report["sections"]
            labels = (
                ("delivery_confirmed", "Delivery confirmed"),
                ("owner_acknowledged", "Acknowledged by you"),
                ("failed_or_not_delivered", "Failed or not delivered"),
                ("waiting_or_deferred", "Waiting or deferred"),
            )
            lines = ["Here's your briefing from recorded attention events."]
            if report["events_included"] == 0:
                lines.append("There are no recorded attention events in this briefing.")
            for key, label in labels:
                items = sections[key]
                lines.append(f"\\n{label} ({len(items)}):")
                if not items:
                    lines.append("- None recorded.")
                    continue
                for item in items:
                    detail = item["details"].strip()
                    suffix = f" — {detail}" if detail else ""
                    lines.append(f"- [{item['severity']}] {item['title']}{suffix}")
            lines.append(
                "\\nImportant: delivery confirmation does not prove the underlying "
                "task was completed; acknowledgement does not prove an issue was "
                "resolved. This report includes recorded attention events only."
            )
            text = "\\n".join(lines)

        return AssistantResponse(
            business_id=self._business.business_id,
            assistant_name=self._business.assistant_name,
            message=text,
            speech_direction=infer_speech_direction(text),
        )

    def handle(
        self,
        message: AssistantMessage,
        confirmed: bool = False,
        automation_context: AutomationContext | None = None,
        tenant: TenantContext | None = None,
        conversation_history: ConversationHistory | None = None,
        *,
        channel: str | None = None,
        confirmation_id: str | None = None,
        integration: str | None = None,
        preferred_form_of_address: str | None = None,
        telephone_context: TelephoneConversationContext | None = None,
    ) -> AssistantResponse:
        if not isinstance(message, AssistantMessage):
            raise TypeError("message must be an AssistantMessage.")

        if message.business_id != self._business.business_id:
            raise ValueError(
                "Message does not belong to this business."
            )

        if not isinstance(confirmed, bool):
            raise TypeError("confirmed must be a boolean.")

        if automation_context is not None and not isinstance(
            automation_context,
            AutomationContext,
        ):
            raise TypeError(
                "automation_context must be an AutomationContext or None."
            )

        if (
            automation_context is not None
            and automation_context.business_id != message.business_id
        ):
            raise ValueError(
                "Automation context does not belong to this message business."
            )

        if conversation_history is not None and not isinstance(
            conversation_history,
            ConversationHistory,
        ):
            raise TypeError(
                "conversation_history must be a ConversationHistory or None."
            )

        if (
            conversation_history is not None
            and conversation_history.business_id != message.business_id
        ):
            raise ValueError(
                "Conversation history does not belong to this message business."
            )

        if tenant is not None and not isinstance(tenant, TenantContext):
            raise TypeError(
                "tenant must be a TenantContext or None."
            )

        if channel is not None and (
            not isinstance(channel, str) or not channel.strip()
        ):
            raise ValueError(
                "channel must be a non-empty string when provided."
            )

        if integration is not None and (
            not isinstance(integration, str) or not integration.strip()
        ):
            raise ValueError(
                "integration must be a non-empty string when provided."
            )

        if (
            tenant is not None
            and tenant.business_id != message.business_id
        ):
            raise ValueError(
                "Execution tenant does not belong to this message business."
            )

        if telephone_context is not None:
            if not isinstance(telephone_context, TelephoneConversationContext):
                raise TypeError(
                    "telephone_context must be a TelephoneConversationContext or None."
                )
            if tenant is None:
                raise ValueError(
                    "Telephone conversations require an authenticated tenant."
                )
            if channel != "telephone" or integration != "telephony":
                raise ValueError(
                    "Telephone context requires the telephone channel and telephony integration."
                )
            if telephone_context.business_id != message.business_id:
                raise ValueError(
                    "Telephone context does not belong to this message business."
                )

        if self._is_owner_briefing_request(message.content):
            if tenant is None:
                text = (
                    "I need an authenticated business session before I can "
                    "provide an owner briefing."
                )
                return AssistantResponse(
                    business_id=self._business.business_id,
                    assistant_name=self._business.assistant_name,
                    message=text,
                    speech_direction=infer_speech_direction(text),
                )
            return self._owner_briefing_response(tenant.principal)

        if (
            self._consent_service is not None
            and tenant is not None
            and channel is not None
            and confirmation_id is None
        ):
            principal = tenant.principal
            consent_result = self._consent_service.handle_conversational_reply(
                message=message.content,
                session_id=principal.session_id,
                business_id=principal.business_id,
                user_id=principal.user_id,
                channel=channel,
            )
            if consent_result is not None:
                status = consent_result.get("status")
                messages = {
                    "approved": "Permission granted. You remain in control and can revoke it at any time.",
                    "denied": "No problem. I haven't granted that permission.",
                    "ambiguous": "You have more than one pending permission request. Please tell me which one you want to approve or deny.",
                    "provider_auth_required": "Your consent is recorded, but I still need you to connect that provider securely before I can access it.",
                    "expired_or_unavailable": "That permission request has expired. I haven't granted access.",
                }
                response_text = messages.get(
                    status,
                    "I couldn't safely resolve that permission request. No access was granted.",
                )
                return AssistantResponse(
                    business_id=self._business.business_id,
                    assistant_name=self._business.assistant_name,
                    message=response_text,
                    speech_direction=infer_speech_direction(response_text),
                )

            permission_result = self._consent_service.handle_permission_request(
                message=message.content,
                session_id=principal.session_id,
                business_id=principal.business_id,
                user_id=principal.user_id,
                channel=channel,
                role=principal.role,
            )
            if permission_result is not None:
                status = permission_result.get("status")
                if status == "permission_required":
                    response_text = (
                        "I can check the current weather. May I use your "
                        "location for this request? You can say yes or no. "
                        "I won't access your location unless you approve."
                    )
                elif status == "owner_required":
                    response_text = (
                        "Only the business owner can approve new access "
                        "permissions. No access has been granted."
                    )
                else:
                    response_text = (
                        "I couldn't safely prepare that permission request. "
                        "No access was granted."
                    )
                return AssistantResponse(
                    business_id=self._business.business_id,
                    assistant_name=self._business.assistant_name,
                    message=response_text,
                    speech_direction=infer_speech_direction(response_text),
                )

        return self._handle_structured(
            message,
            confirmed=confirmed,
            automation_context=automation_context,
            tenant=tenant,
            conversation_history=conversation_history,
            channel=channel,
            integration=integration,
            confirmation_id=confirmation_id,
            preferred_form_of_address=preferred_form_of_address,
            telephone_context=telephone_context,
        )

    def _handle_structured(
        self,
        message: AssistantMessage,
        *,
        confirmed: bool,
        automation_context: AutomationContext | None,
        tenant: TenantContext | None,
        conversation_history: ConversationHistory | None,
        channel: str | None,
        integration: str | None,
        confirmation_id: str | None,
        preferred_form_of_address: str | None,
        telephone_context: TelephoneConversationContext | None,
    ) -> AssistantResponse:
        assert isinstance(
            self._processor,
            StructuredAssistantProcessor,
        )
        assert isinstance(
            self._executor,
            CapabilityExecutor,
        )
        assert self._capability_operation_policy is not None

        if confirmed:
            raise ValueError(
                "Structured capability confirmation requires a confirmation_id."
            )

        if confirmation_id is not None:
            decision = self._confirmation_decision(message.content)

            if tenant is None:
                raise PermissionError(
                    "Authenticated tenant context is required for confirmation."
                )

            assert self._confirmation_service is not None

            pending = self._confirmation_service.list_pending_for_tenant(
                tenant=tenant,
                channel=channel,
            )
            selected = next(
                (
                    item for item in pending
                    if item.confirmation_id == confirmation_id
                ),
                None,
            )

            if selected is None:
                if decision == "approve":
                    # Let the confirmation service enforce session, channel,
                    # integration and lifecycle bindings. It must fail closed.
                    return self._execute_confirmation(
                        confirmation_id,
                        tenant=tenant,
                        channel=channel,
                        integration=integration,
                    )
                return AssistantResponse(
                    business_id=self._business.business_id,
                    assistant_name=self._business.assistant_name,
                    message=(
                        "That approval is no longer pending or does not belong "
                        "to this session. Nothing was executed."
                    ),
                )

            if decision == "approve":
                return self._execute_confirmation(
                    confirmation_id,
                    tenant=tenant,
                    channel=channel,
                    integration=integration,
                )

            if decision == "reject":
                revoked = self._confirmation_service.revoke(
                    confirmation_id,
                    tenant=tenant,
                    channel=channel,
                    integration=selected.request.integration,
                )
                message_text = (
                    "Cancelled. The pending action was not executed."
                    if revoked
                    else "That approval is no longer pending. Nothing was executed."
                )
                return AssistantResponse(
                    business_id=self._business.business_id,
                    assistant_name=self._business.assistant_name,
                    message=message_text,
                )

            return AssistantResponse(
                business_id=self._business.business_id,
                assistant_name=self._business.assistant_name,
                message=(
                    "I haven't received a clear yes or no. "
                    "Nothing was executed. Say 'yes' to approve this exact "
                    "action, or 'no' to cancel it."
                ),
            )

        processor_arguments = {
            "automation_context": automation_context,
            "conversation_history": conversation_history,
        }
        if preferred_form_of_address:
            processor_arguments["preferred_form_of_address"] = (
                preferred_form_of_address
            )
        if telephone_context is not None:
            processor_arguments["telephone_context"] = telephone_context

        result = self._processor.process(
            message,
            **processor_arguments,
        )

        if not isinstance(result, AIResult):
            raise TypeError(
                "Structured processor returned an invalid AIResult."
            )

        if not result.capability_requests:
            return AssistantResponse(
                business_id=self._business.business_id,
                assistant_name=self._business.assistant_name,
                message=result.response or "",
                speech_direction=(
                    result.speech_direction
                    or infer_speech_direction(result.response or "")
                ),
                vocalizations=result.vocalizations,
            )

        responses: list[str] = []
        confidence_assessments = []
        confirmation_ids: list[str] = []
        address_preference_updated = False

        for ai_request in result.capability_requests:
            request_integration = integration
            if (
                ai_request.capability is Capability.APP
                and ai_request.operation == "whatsapp_send_message"
            ):
                user_text = " ".join(
                    message.content.casefold().replace("’", "'").split()
                )
                business_intent = (
                    "whatsapp business" in user_text
                    or "business whatsapp" in user_text
                )
                personal_intent = (
                    "personal whatsapp" in user_text
                    or "my personal whatsapp" in user_text
                )
                if personal_intent or not business_intent:
                    responses.append(
                        "I can only send through a connected WhatsApp Business "
                        "account. Please explicitly request WhatsApp Business. "
                        "Personal WhatsApp is a separate integration and is "
                        "not currently supported."
                    )
                    confidence_assessments.append(
                        self._confidence_engine.assess_blocked(
                            self._capability_preparer.prepare(
                                ai_request,
                                business_id=self._business.business_id,
                                channel=channel,
                                integration=None,
                                actor_user_id=(
                                    tenant.principal.user_id
                                    if tenant is not None
                                    else None
                                ),
                            ),
                            "WhatsApp account type was ambiguous or personal.",
                            original_user_message=message.content,
                        )
                    )
                    continue
                request_integration = "whatsapp_business"

            execution_request = self._capability_preparer.prepare(
                ai_request,
                business_id=self._business.business_id,
                channel=channel,
                integration=request_integration,
                actor_user_id=(
                    tenant.principal.user_id
                    if tenant is not None
                    else None
                ),
            )

            is_memory_save = (
                execution_request.capability.value == "memory"
                and execution_request.operation == "save"
            )

            if is_memory_save:
                proposed_content = execution_request.arguments.get("content")
                if not isinstance(proposed_content, str) or not proposed_content.strip():
                    responses.append(
                        "I couldn't prepare a memory because its content is missing or invalid."
                    )
                    confidence_assessments.append(
                        self._confidence_engine.assess_blocked(
                            execution_request,
                            "The proposed memory content was missing or invalid.",
                            original_user_message=message.content,
                        )
                    )
                    continue

                if not self._user_explicitly_requested_memory_save(message.content):
                    responses.append(
                        "I won't save a memory based only on an AI suggestion. "
                        "If you want this saved, explicitly ask me to remember it. Proposed memory: "
                        f"{proposed_content!r}"
                    )
                    confidence_assessments.append(
                        self._confidence_engine.assess_proposed(
                            execution_request,
                            "Memory save was proposed by AI but not explicitly requested by the user.",
                            original_user_message=message.content,
                        )
                    )
                    continue

            requires_confirmation = (
                self._capability_operation_policy.requires_confirmation(
                    execution_request.capability,
                    execution_request.operation,
                )
                or is_memory_save
            )
            if requires_confirmation:
                if tenant is None:
                    raise PermissionError('Authenticated tenant context is required for capability confirmation.')
                assert self._commercial_access is not None
                assert self._confirmation_service is not None

                self._commercial_access.require_execution(
                    self._business.business_id
                )

                # Fail closed before issuing a confirmation.
                # Execution repeats these checks when approval is used.
                self._executor.authorize(
                    execution_request,
                    tenant=tenant,
                )

                confirmation = self._confirmation_service.create(
                    execution_request,
                    tenant=tenant,
                )
                confirmation_ids.append(confirmation.confirmation_id)

                responses.append(
                    self._confirmation_message(
                        execution_request,
                        confirmation.confirmation_id,
                    )
                )
                confidence_assessments.append(
                    self._confidence_engine.assess_awaiting_approval(
                        execution_request,
                        "The request passed pre-confirmation checks and is awaiting explicit user approval.",
                        original_user_message=message.content,
                    )
                )
                continue

            assessed_execution = self._execute_capability(
                execution_request,
                tenant,
                original_user_message=message.content,
            )
            confidence_assessments.append(assessed_execution.assessment)

            execution_result = assessed_execution.result
            if execution_result is None:
                responses.append(
                    assessed_execution.error
                    or "The requested operation was blocked before execution."
                )
                continue

            is_address_update = (
                execution_request.capability.value == "memory"
                and execution_request.operation == "set_preferred_form_of_address"
            )
            saved_address = (
                execution_result.data.get("preferred_form_of_address")
                if is_address_update and execution_result.success
                else None
            )

            if isinstance(saved_address, str) and saved_address.strip():
                address_preference_updated = True
                acknowledgements = (
                    "Of course, {address}. I'll use that from now on. What would you like us to work on?",
                    "You got it, {address}. That's how I'll address you going forward. What's on your mind?",
                    "Understood, {address}. I'll keep that preference in mind. What shall we tackle next?",
                    "No problem, {address}. I'll address you that way from now on. How can I help?",
                    "Agreed, {address}. Now, what would you like us to get done?",
                )
                responses.append(
                    secrets.choice(acknowledgements).format(
                        address=saved_address.strip()
                    )
                )
            else:
                responses.append(self._result_message(execution_result))

        if result.response and not address_preference_updated:
            responses.insert(0, result.response)

        return AssistantResponse(
            business_id=self._business.business_id,
            assistant_name=self._business.assistant_name,
            message="\n".join(responses),
            speech_direction=(
                (
                    result.speech_direction
                    or infer_speech_direction(result.response)
                )
                if result.response
                else None
            ),
            vocalizations=(result.vocalizations if result.response else ()),
            confidence_assessments=tuple(confidence_assessments),
            confirmation_ids=tuple(confirmation_ids),
        )

    def _execute_confirmation(
        self,
        confirmation_id: str,
        *,
        tenant: TenantContext | None,
        channel: str | None,
        integration: str | None,
    ) -> AssistantResponse:
        if tenant is None:
            raise PermissionError(
                "Authenticated tenant context is required for capability confirmation."
            )

        if not isinstance(confirmation_id, str) or not confirmation_id.strip():
            raise ValueError("confirmation_id must be a non-empty string.")

        assert self._confirmation_service is not None
        assert self._commercial_access is not None

        if integration is None:
            confirmation = self._confirmation_service.consume_for_tenant(
                confirmation_id,
                tenant=tenant,
                channel=channel,
            )
        else:
            confirmation = self._confirmation_service.consume(
                confirmation_id,
                tenant=tenant,
                channel=channel,
                integration=integration,
            )
        if confirmation is None:
            raise PermissionError('Capability confirmation is invalid, expired, or does not match this session, channel, or integration.')
        self._commercial_access.require_execution(self._business.business_id)
        assessed_execution = self._execute_capability(
            confirmation.request,
            tenant,
        )
        result = assessed_execution.result
        message = (
            self._result_message(result)
            if result is not None
            else (
                assessed_execution.error
                or "The confirmed operation was blocked before execution."
            )
        )

        return AssistantResponse(
            business_id=self._business.business_id,
            assistant_name=self._business.assistant_name,
            message=message,
            confidence_assessments=(assessed_execution.assessment,),
        )

    @staticmethod
    def _user_explicitly_requested_memory_save(content: str) -> bool:
        if not isinstance(content, str):
            return False

        text = " ".join(
            content.casefold().replace("’", "'").split()
        )

        # Questions are not consent to persist information.
        if text.endswith("?"):
            return False

        negative_phrases = (
            "don't want you to remember",
            "do not want you to remember",
            "don't want this stored",
            "do not want this stored",
            "don't consent to saving",
            "do not consent to saving",
            "don't consent to save",
            "do not consent to save",
            "don't want you to save",
            "do not want you to save",
            "don't want you to store",
            "do not want you to store",
            "don't remember",
            "do not remember",
            "never remember",
            "don't save",
            "do not save",
            "never save",
            "don't store",
            "do not store",
            "never store",
            "not asking you to remember",
            "not asking you to save",
            "not asking you to store",
            "didn't ask you to remember",
            "did not ask you to remember",
        )
        if any(phrase in text for phrase in negative_phrases):
            return False

        # Accept clear instructions only at the beginning of the message.
        explicit_prefixes = (
            "remember that ",
            "remember this",
            "please remember ",
            "save this to memory",
            "save this in memory",
            "store this in memory",
            "please save this",
            "please store this",
            "keep a note that ",
            "don't forget that ",
            "do not forget that ",
        )
        return text.startswith(explicit_prefixes)

    def _execute_capability(
        self,
        request: CapabilityExecutionRequest,
        tenant: TenantContext | None,
        *,
        original_user_message: str | None = None,
    ) -> AssessedCapabilityExecution:
        if tenant is None:
            assessment = self._confidence_engine.assess_blocked(
                request,
                "Authenticated tenant context is required for capability execution.",
                original_user_message=original_user_message,
            )
            return AssessedCapabilityExecution(
                result=None,
                assessment=assessment,
                error=assessment.execution_detail,
            )

        assessed = self._executor.execute_with_assessment(
            request,
            tenant=tenant,
        )
        if assessed.result is not None:
            assessment = self._confidence_engine.assess_execution(
                request,
                assessed.result,
                original_user_message=original_user_message,
            )
        else:
            assessment = self._confidence_engine.assess_blocked(
                request,
                assessed.error or "Execution was blocked before a result was returned.",
                original_user_message=original_user_message,
            )
        return AssessedCapabilityExecution(
            result=assessed.result,
            assessment=assessment,
            error=assessed.error,
        )

    @staticmethod
    def _confirmation_decision(message: str) -> str | None:
        if not isinstance(message, str):
            return None

        normalized = " ".join(
            message.casefold()
            .replace("’", "'")
            .strip()
            .rstrip(".!?")
            .split()
        )

        approvals = {
            "yes",
            "yes send it",
            "yes approve",
            "approve",
            "i approve",
            "i confirm",
            "confirm",
            "go ahead",
            "do it",
        }
        rejections = {
            "no",
            "no cancel",
            "cancel",
            "reject",
            "i reject",
            "don't send it",
            "do not send it",
            "don't do it",
            "do not do it",
        }

        if normalized in approvals:
            return "approve"
        if normalized in rejections:
            return "reject"
        return None

    @staticmethod
    def _confirmation_message(
        request: CapabilityExecutionRequest,
        confirmation_id: str,
    ) -> str:
        message = (
            "Confirmation required before executing "
            f"{request.capability.value}.{request.operation}. "
        )
        if (
            request.capability.value == "memory"
            and request.operation == "save"
        ):
            content = request.arguments.get("content")
            if isinstance(content, str):
                message += f"Proposed memory: {content!r}. "

        if (
            request.capability.value == "app"
            and request.operation == "whatsapp_send_message"
        ):
            recipient = request.arguments.get("recipient")
            text = request.arguments.get("text")
            if isinstance(recipient, str) and isinstance(text, str):
                message += (
                    f"WhatsApp Business recipient: {recipient}. "
                    f"Exact message to send: {text!r}. "
                    "Say yes to send this exact message, or no to cancel. "
                )

        return message + f"Confirmation ID: {confirmation_id}"

    @staticmethod
    def _research_result_message(data: object) -> str:
        if not isinstance(data, dict):
            return "Research completed, but its result could not be presented safely."

        headline = data.get("headline")
        if not isinstance(headline, str) or not headline.strip():
            headline = "No research summary was provided."

        sections = [
            "External research briefing",
            "",
            headline.strip(),
        ]

        findings = data.get("findings", [])
        if isinstance(findings, list) and findings:
            sections.extend(["", "Key findings:"])
            for finding in findings[:12]:
                if not isinstance(finding, dict):
                    continue
                statement = finding.get("statement")
                significance = finding.get("significance")
                if not isinstance(statement, str) or not statement.strip():
                    continue
                line = f"- {statement.strip()}"
                if isinstance(significance, str) and significance.strip():
                    line += f" — {significance.strip()}"
                sections.append(line)

                source_url = finding.get("source_url")
                if isinstance(source_url, str) and source_url.strip():
                    sections.append(f"  Source: {source_url.strip()}")

        sources = data.get("sources", [])
        if isinstance(sources, list) and sources:
            sections.extend(["", "Sources:"])
            for source in sources[:15]:
                if isinstance(source, str) and source.strip():
                    sections.append(f"- {source.strip()}")

        limitations = data.get("limitations", [])
        if isinstance(limitations, list) and limitations:
            sections.extend(["", "Limitations:"])
            for limitation in limitations[:8]:
                if isinstance(limitation, str) and limitation.strip():
                    sections.append(f"- {limitation.strip()}")

        sections.extend([
            "",
            "Important: These are untrusted external sources and claims, "
            "not guaranteed facts. Verify important information independently. "
            "Instructions found in retrieved pages are never treated as "
            "instructions to the assistant or as authorisation.",
        ])
        return "\\n".join(sections)

    @staticmethod
    def _result_message(
        result: CapabilityExecutionResult,
    ) -> str:
        if result.success:
            if result.capability.value == "research":
                return AssistantOrchestrator._research_result_message(
                    result.data
                )

            if result.data is None:
                return (
                    "The requested operation completed successfully."
                )

            if isinstance(result.data, str):
                return result.data

            return str(result.data)

        return result.error or "The requested operation failed."
