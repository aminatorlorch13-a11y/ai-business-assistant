import pytest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock


from app.assistant.ai_capability_request import AICapabilityRequest
from app.assistant.ai_result import AIResult
from app.assistant.capability import Capability
from app.assistant.capability_confirmation_service import (
    CapabilityConfirmationService,
)
from app.assistant.capability_preparation import CapabilityExecutionPreparer
from app.assistant.execution import (
    CapabilityExecutionRequest,
    CapabilityExecutionResult,
)
from app.assistant.message import AssistantMessage
from app.assistant.orchestrator import AssistantOrchestrator
from app.assistant.speech_direction import SpeechDirection, VocalizationEvent
from app.assistant.structured_processor import StructuredAssistantProcessor
from app.commercial.access import BusinessAccessService
from app.commercial.state import BusinessCommercialState, CommercialStatus
from app.persistence.commercial_state_repository import SQLiteCommercialStateRepository
from app.identity.models import AuthenticatedPrincipal, UserRole
from app.identity.tenant import TenantContext
from app.models.business import Business
from app.persistence.capability_confirmation import (
    SQLiteCapabilityConfirmationRepository,
)
from app.persistence.database import SQLiteDatabase
from app.trust.capability_executor import CapabilityExecutor
from app.ai.confidence_engine import (
    AssessedCapabilityExecution,
    ConfidenceAssessmentEngine,
)
from app.trust.capability_operation_policy import CapabilityOperationPolicy




BUSINESS_ID = "business-001"


def make_business() -> Business:
    return Business(
        business_id=BUSINESS_ID,
        name="Business One",
        owner_name="Owner One",
        assistant_name="Business Assistant",
        assistant_voice="female",
    )


def make_tenant(business_id: str = BUSINESS_ID) -> TenantContext:
    principal = AuthenticatedPrincipal(
        user_id="user-001",
        business_id=business_id,
        role=UserRole.OWNER,
        session_id="session-001",
    )
    return TenantContext(
        business_id=business_id,
        principal=principal,
    )


def make_save_request() -> AICapabilityRequest:
    return AICapabilityRequest(
        capability=Capability.MEMORY,
        operation="save",
        arguments={
            "memory_id": "memory-001",
            "content": "Customer prefers email.",
            "memory_type": "customer_preference",
            "importance": 5,
        },
        reason="Remember customer's preference.",
        reversible=True,
    )


def make_structured_stack(tmp_path: Path):
    processor = Mock(spec=StructuredAssistantProcessor)
    executor = Mock(spec=CapabilityExecutor)
    confidence_engine = ConfidenceAssessmentEngine()

    def assessed_execution(request, *, tenant):
        try:
            execution_result = executor.execute(request, tenant=tenant)
        except PermissionError as exc:
            assessment = confidence_engine.assess_blocked(request, str(exc))
            return AssessedCapabilityExecution(
                result=None,
                assessment=assessment,
                error=str(exc),
            )

        return AssessedCapabilityExecution(
            result=execution_result,
            assessment=confidence_engine.assess_execution(
                request,
                execution_result,
            ),
        )

    executor.execute_with_assessment.side_effect = assessed_execution

    database = SQLiteDatabase(tmp_path / "orchestrator.sqlite3")
    database.initialize()

    with database.transaction() as connection:
        connection.execute(
            """
            INSERT INTO businesses(
                business_id,
                name,
                owner_name,
                assistant_name,
                assistant_voice
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                BUSINESS_ID,
                "Business One",
                "Owner One",
                "Business Assistant",
                "female",
            ),
        )
        connection.execute(
            """
            INSERT INTO users(
                user_id,
                display_name,
                email
            )
            VALUES (?, ?, ?)
            """,
            (
                "user-001",
                "Owner One",
                "owner@example.com",
            ),
        )

    SQLiteCommercialStateRepository(database).save(
        BusinessCommercialState(
            BUSINESS_ID,
            CommercialStatus.ACTIVE,
        )
    )

    confirmation_repository = SQLiteCapabilityConfirmationRepository(
        database
    )
    confirmation_service = CapabilityConfirmationService(
        confirmation_repository,
        clock=lambda: datetime(
            2026,
            9,
            20,
            15,
            30,
            tzinfo=timezone.utc,
        ),
    )
    commercial_access = BusinessAccessService(
        database,
        clock=lambda: datetime(
            2026,
            9,
            20,
            15,
            30,
            tzinfo=timezone.utc,
        ),
    )

    # The production signup path normally provisions these records.
    # Tests create them explicitly so the security boundary is real.
    with database.transaction() as connection:
        connection.execute(
            """
            INSERT INTO business_capability_entitlements(
                business_id,
                configured_at
            )
            VALUES (?, ?)
            """,
            (
                BUSINESS_ID,
                "2026-09-20T15:30:00+00:00",
            ),
        )
        connection.execute(
            """
            INSERT INTO business_capability_grants(
                business_id,
                capability
            )
            VALUES (?, ?)
            """,
            (
                BUSINESS_ID,
                "memory",
            ),
        )

    operation_policy = CapabilityOperationPolicy(
        confirmation_by_operation={
            Capability.MEMORY: {
                "save": False,
                "get": False,
                "list": False,
                "delete": True,
            }
        }
    )

    return (
        processor,
        executor,
        operation_policy,
        confirmation_service,
        commercial_access,
        database,
    )



def make_orchestrator(
    processor,
    executor,
    policy,
    confirmation_service,
    commercial_access,
    owner_attention_service=None,
):
    return AssistantOrchestrator(
        business=make_business(),
        processor=processor,
        executor=executor,
        capability_operation_policy=policy,
        confirmation_service=confirmation_service,
        commercial_access=commercial_access,
        owner_attention_service=owner_attention_service,
    )


def test_orchestrator_executes_interpreted_action(tmp_path):
    processor, executor, policy, confirmation_service, commercial_access, _database = (
        make_structured_stack(tmp_path)
    )

    processor.process.return_value = AIResult(
        capability_requests=(make_save_request(),)
    )
    executor.execute.return_value = CapabilityExecutionResult(
        success=True,
        capability=Capability.MEMORY,
        operation="save",
        business_id=BUSINESS_ID,
        data="Memory saved.",
    )

    orchestrator = make_orchestrator(
        processor,
        executor,
        policy,
        confirmation_service,
        commercial_access,
    )

    message = AssistantMessage(
        business_id=BUSINESS_ID,
        content="Please remember that the customer prefers email.",
    )

    tenant = make_tenant()
    first = orchestrator.handle(
        message,
        tenant=tenant,
    )
    assert "Confirmation ID: " in first.message
    confirmation_id = first.message.split("Confirmation ID: ", 1)[1]
    result = orchestrator.handle(
        AssistantMessage(
            business_id=BUSINESS_ID,
            content="yes",
        ),
        tenant=tenant,
        confirmation_id=confirmation_id,
    )

    assert result.message == "Memory saved."
    processor.process.assert_called_once()
    executor.execute.assert_called_once()

    request = executor.execute.call_args.args[0]
    assert isinstance(request, CapabilityExecutionRequest)
    assert request.capability is Capability.MEMORY
    assert request.operation == "save"
    assert request.business_id == BUSINESS_ID


def test_orchestrator_rejects_interpretation_for_another_business(tmp_path):
    processor, executor, policy, confirmation_service, commercial_access, _database = (
        make_structured_stack(tmp_path)
    )

    orchestrator = make_orchestrator(
        processor,
        executor,
        policy,
        confirmation_service,
        commercial_access,
    )

    with pytest.raises(
        ValueError,
        match="Execution tenant does not belong to this message business",
    ):
        orchestrator.handle(
            AssistantMessage(
                business_id=BUSINESS_ID,
                content="Please remember this.",
            ),
            tenant=make_tenant("business-999"),
        )

    processor.process.assert_not_called()
    executor.execute.assert_not_called()


def test_orchestrator_does_not_return_success_when_execution_fails(tmp_path):
    processor, executor, policy, confirmation_service, commercial_access, _database = (
        make_structured_stack(tmp_path)
    )

    processor.process.return_value = AIResult(
        capability_requests=(make_save_request(),)
    )
    executor.execute.return_value = CapabilityExecutionResult(
        success=False,
        capability=Capability.MEMORY,
        operation="save",
        business_id=BUSINESS_ID,
        error="Memory persistence failed.",
    )

    orchestrator = make_orchestrator(
        processor,
        executor,
        policy,
        confirmation_service,
        commercial_access,
    )

    tenant = make_tenant()
    first = orchestrator.handle(
        AssistantMessage(
                business_id=BUSINESS_ID,
                content="Please remember this.",
            ),
        tenant=tenant,
    )
    assert "Confirmation ID: " in first.message
    confirmation_id = first.message.split("Confirmation ID: ", 1)[1]
    result = orchestrator.handle(
        AssistantMessage(
                business_id=BUSINESS_ID,
                content="yes",
            ),
        tenant=tenant,
        confirmation_id=confirmation_id,
    )

    assert result.message == "Memory persistence failed."
    assert "successfully" not in result.message.lower()
    executor.execute.assert_called_once()


def test_orchestrator_forwards_authenticated_tenant_to_executor(tmp_path):
    processor, executor, policy, confirmation_service, commercial_access, _database = (
        make_structured_stack(tmp_path)
    )

    processor.process.return_value = AIResult(
        capability_requests=(make_save_request(),)
    )
    executor.execute.return_value = CapabilityExecutionResult(
        success=True,
        capability=Capability.MEMORY,
        operation="save",
        business_id=BUSINESS_ID,
        data="Memory saved.",
    )

    orchestrator = make_orchestrator(
        processor,
        executor,
        policy,
        confirmation_service,
        commercial_access,
    )

    tenant = make_tenant()

    first = orchestrator.handle(
        AssistantMessage(
                business_id=BUSINESS_ID,
                content="Please remember this.",
            ),
        tenant=tenant,
    )
    assert "Confirmation ID: " in first.message
    confirmation_id = first.message.split("Confirmation ID: ", 1)[1]
    orchestrator.handle(
        AssistantMessage(
                business_id=BUSINESS_ID,
                content="yes",
            ),
        tenant=tenant,
        confirmation_id=confirmation_id,
    )

    executor.execute.assert_called_once()
    assert executor.execute.call_args.kwargs["tenant"] is tenant


def test_orchestrator_rejects_wrong_execution_tenant_before_processing(tmp_path):
    processor, executor, policy, confirmation_service, commercial_access, _database = (
        make_structured_stack(tmp_path)
    )

    orchestrator = make_orchestrator(
        processor,
        executor,
        policy,
        confirmation_service,
        commercial_access,
    )

    with pytest.raises(
        ValueError,
        match="Execution tenant does not belong to this message business",
    ):
        orchestrator.handle(
            AssistantMessage(
                business_id=BUSINESS_ID,
                content="Please remember this.",
            ),
            tenant=make_tenant("business-999"),
        )

    processor.process.assert_not_called()
    executor.execute.assert_not_called()


def test_orchestrator_rejects_invalid_tenant_before_processing(tmp_path):
    processor, executor, policy, confirmation_service, commercial_access, _database = (
        make_structured_stack(tmp_path)
    )

    orchestrator = make_orchestrator(
        processor,
        executor,
        policy,
        confirmation_service,
        commercial_access,
    )

    with pytest.raises(
        TypeError,
        match="tenant must be a TenantContext or None",
    ):
        orchestrator.handle(
            AssistantMessage(
                business_id=BUSINESS_ID,
                content="Please remember this.",
            ),
            tenant=object(),
        )

    processor.process.assert_not_called()
    executor.execute.assert_not_called()


def test_orchestrator_preserves_existing_web_execution_without_tenant(tmp_path):
    processor, executor, policy, confirmation_service, commercial_access, _database = (
        make_structured_stack(tmp_path)
    )

    processor.process.return_value = AIResult(
        capability_requests=(make_save_request(),)
    )
    executor.execute.return_value = CapabilityExecutionResult(
        success=True,
        capability=Capability.MEMORY,
        operation="save",
        business_id=BUSINESS_ID,
        data="Memory saved.",
    )

    orchestrator = make_orchestrator(
        processor,
        executor,
        policy,
        confirmation_service,
        commercial_access,
    )

    with pytest.raises(
        PermissionError,
        match="Authenticated tenant context is required for capability confirmation",
    ):
        orchestrator.handle(
            AssistantMessage(
                business_id=BUSINESS_ID,
                content="Please remember this.",
            ),
            channel="web",
        )

    processor.process.assert_called_once()
    executor.execute.assert_not_called()


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("Remember that I prefer email.", True),
        ("Please remember that I prefer email.", True),
        ("Please save this to memory: I prefer email.", True),
        ("Keep a note that I prefer email.", True),
        ("Don't forget that I prefer email.", True),
        ("What email service should I use?", False),
        ("Can you remember that I prefer email?", False),
        ("Can you remember that?", False),
        ("I do not want you to remember that I prefer email.", False),
        ("I don't want you to remember that I prefer email.", False),
        ("Remember that I don't want this stored.", False),
        ("Remember that I do not consent to saving this.", False),
        ("Please do not save this to memory.", False),
        ("Please do not store this in memory.", False),
        ("The assistant suggests saving my email preference.", False),
        ("I was going to ask you to remember that I prefer email.", False),
        ("", False),
    ],
)
def test_memory_save_requires_clear_affirmative_consent(content, expected):
    assert (
        AssistantOrchestrator._user_explicitly_requested_memory_save(content)
        is expected
    )



@pytest.mark.parametrize(
    ("operation", "arguments"),
    [
        ("gmail_search", {"query": "from:example.com", "max_results": 5}),
        ("gmail_read", {"message_id": "gmail-message-001"}),
    ],
)
def test_gmail_read_only_operations_preserve_authenticated_context(
    tmp_path,
    operation,
    arguments,
):
    (
        processor,
        executor,
        _old_policy,
        confirmation_service,
        commercial_access,
        _database,
    ) = make_structured_stack(tmp_path)

    processor.process.return_value = AIResult(
        capability_requests=(
            AICapabilityRequest(
                capability=Capability.COMMUNICATION,
                operation=operation,
                arguments=arguments,
                reason="The user explicitly requested Gmail access.",
                reversible=True,
            ),
        )
    )

    executor.execute.return_value = CapabilityExecutionResult(
        success=True,
        capability=Capability.COMMUNICATION,
        operation=operation,
        business_id=BUSINESS_ID,
        data={"status": "Gmail operation completed."},
    )

    policy = CapabilityOperationPolicy(
        confirmation_by_operation={
            Capability.COMMUNICATION: {
                "gmail_search": False,
                "gmail_read": False,
            }
        }
    )

    orchestrator = make_orchestrator(
        processor,
        executor,
        policy,
        confirmation_service,
        commercial_access,
    )

    tenant = make_tenant()

    response = orchestrator.handle(
        AssistantMessage(
            business_id=BUSINESS_ID,
            content="Find my latest email.",
        ),
        tenant=tenant,
        channel="web",
        integration="gmail",
    )

    assert "Gmail operation completed." in response.message
    processor.process.assert_called_once()
    executor.execute.assert_called_once()
    executor.authorize.assert_not_called()

    execution_request = executor.execute.call_args.args[0]

    assert isinstance(execution_request, CapabilityExecutionRequest)
    assert execution_request.capability is Capability.COMMUNICATION
    assert execution_request.operation == operation
    assert execution_request.business_id == BUSINESS_ID
    assert execution_request.actor_user_id == tenant.principal.user_id
    assert execution_request.integration == "gmail"
    assert execution_request.channel == "web"
    assert dict(execution_request.arguments) == arguments


def _handle_speech_test_result(tmp_path, ai_result):
    (
        processor,
        executor,
        policy,
        confirmation_service,
        commercial_access,
        _database,
    ) = make_structured_stack(tmp_path)
    processor.process.return_value = ai_result
    orchestrator = make_orchestrator(
        processor,
        executor,
        policy,
        confirmation_service,
        commercial_access,
    )
    response = orchestrator.handle(
        AssistantMessage(
            business_id=BUSINESS_ID,
            content="Hello.",
        ),
        tenant=make_tenant(),
    )
    return response, executor


def test_orchestrator_infers_speech_direction_when_ai_does_not_supply_one(
    tmp_path,
):
    response, _executor = _handle_speech_test_result(
        tmp_path,
        AIResult(response="Congratulations! You did it."),
    )

    assert response.speech_direction == SpeechDirection(emotion="excited")


def test_orchestrator_preserves_explicit_ai_speech_direction(tmp_path):
    explicit_direction = SpeechDirection(emotion="soothing", delivery="soft")
    response, _executor = _handle_speech_test_result(
        tmp_path,
        AIResult(
            response="Congratulations! You did it.",
            speech_direction=explicit_direction,
        ),
    )

    assert response.speech_direction is explicit_direction


def test_orchestrator_does_not_infer_direction_for_capability_only_response(
    tmp_path,
):
    response, executor = _handle_speech_test_result(
        tmp_path,
        AIResult(capability_requests=(make_save_request(),)),
    )

    assert response.speech_direction is None
    assert response.vocalizations == ()
    assert "won't save a memory" in response.message
    executor.execute.assert_not_called()


def test_orchestrator_preserves_ai_proposed_vocalizations(tmp_path):
    vocalizations = (VocalizationEvent(kind="chuckle", position=5),)
    response, _executor = _handle_speech_test_result(
        tmp_path,
        AIResult(
            response="Haha, that is funny.",
            vocalizations=vocalizations,
        ),
    )

    assert response.vocalizations == vocalizations


def test_owner_briefing_returns_recorded_attention_sections(tmp_path):
    processor, executor, policy, confirmation_service, commercial_access, _database = (
        make_structured_stack(tmp_path)
    )
    attention = Mock()
    attention.build_owner_briefing.return_value = {
        "events_included": 1,
        "sections": {
            "delivery_confirmed": [{
                "severity": "high",
                "title": "Daily report sent",
                "details": "Sent to the owner.",
            }],
            "owner_acknowledged": [],
            "failed_or_not_delivered": [],
            "waiting_or_deferred": [],
        },
    }
    orchestrator = make_orchestrator(
        processor, executor, policy, confirmation_service, commercial_access,
        owner_attention_service=attention,
    )
    tenant = make_tenant()

    response = orchestrator.handle(
        AssistantMessage(
            business_id=BUSINESS_ID,
            content="Brief me on what you did and what you left out.",
        ),
        tenant=tenant,
    )

    assert "Delivery confirmed (1)" in response.message
    assert "Daily report sent" in response.message
    assert "Failed or not delivered (0)" in response.message
    assert "does not prove the underlying task was completed" in response.message
    attention.build_owner_briefing.assert_called_once_with(
        tenant.principal, BUSINESS_ID,
    )
    processor.process.assert_not_called()
    executor.execute.assert_not_called()


def test_non_owner_cannot_access_owner_briefing(tmp_path):
    processor, executor, policy, confirmation_service, commercial_access, _database = (
        make_structured_stack(tmp_path)
    )
    attention = Mock()
    orchestrator = make_orchestrator(
        processor, executor, policy, confirmation_service, commercial_access,
        owner_attention_service=attention,
    )
    principal = AuthenticatedPrincipal(
        user_id="user-001",
        business_id=BUSINESS_ID,
        role=UserRole.ADMIN,
        session_id="session-admin",
    )
    tenant = TenantContext(business_id=BUSINESS_ID, principal=principal)

    response = orchestrator.handle(
        AssistantMessage(business_id=BUSINESS_ID, content="Brief me."),
        tenant=tenant,
    )

    assert "only to the authenticated business owner" in response.message
    attention.build_owner_briefing.assert_not_called()
    processor.process.assert_not_called()
    executor.execute.assert_not_called()


def test_ordinary_message_does_not_trigger_owner_briefing(tmp_path):
    processor, executor, policy, confirmation_service, commercial_access, _database = (
        make_structured_stack(tmp_path)
    )
    processor.process.return_value = AIResult(response="Hello there.")
    attention = Mock()
    orchestrator = make_orchestrator(
        processor, executor, policy, confirmation_service, commercial_access,
        owner_attention_service=attention,
    )

    response = orchestrator.handle(
        AssistantMessage(business_id=BUSINESS_ID, content="Hello."),
        tenant=make_tenant(),
    )

    assert response.message == "Hello there."
    attention.build_owner_briefing.assert_not_called()
    processor.process.assert_called_once()
