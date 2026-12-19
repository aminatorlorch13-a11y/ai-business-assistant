from __future__ import annotations

import hashlib

from app.assistant.conversation import (
    ConversationHistory,
    ConversationRole,
    ConversationTurn,
)
from app.assistant.message import AssistantMessage
from app.assistant.response import AssistantResponse
from app.assistant.telephone_context import TelephoneConversationContext
from app.identity.tenant import TenantContext
from app.models.business import Business
from app.owner.models import OwnerLifestylePreferences
from app.persistence.telephony_repository import SQLiteTelephonyRepository


class TelephoneConversationService:
    """Tenant-scoped telephone turns routed through the trusted orchestrator."""

    def __init__(self, *, telephony_repository: SQLiteTelephonyRepository,
                 orchestrator) -> None:
        if not isinstance(telephony_repository, SQLiteTelephonyRepository):
            raise TypeError("A SQLiteTelephonyRepository is required.")
        if orchestrator is None or not callable(getattr(orchestrator, "handle", None)):
            raise TypeError("A working AssistantOrchestrator is required.")
        self._telephony = telephony_repository
        self._orchestrator = orchestrator

    def _load_history(
        self, *, call_session_id: str, business_id: str, user_id: str,
    ) -> tuple[ConversationHistory, int]:
        saved = self._telephony.get_conversation_turns(
            call_session_id=call_session_id,
            business_id=business_id,
            user_id=user_id,
        )
        turns = tuple(
            ConversationTurn(
                business_id=business_id,
                role=(
                    ConversationRole.USER
                    if item["speaker"] == "owner"
                    else ConversationRole.ASSISTANT
                ),
                content=str(item["content"]),
            )
            for item in saved
        )
        return ConversationHistory(
            business_id=business_id,
            turns=turns,
        ), len(saved)

    def handle_transcript(
        self,
        *,
        call_session_id: str,
        provider_event_id: str,
        tenant: TenantContext,
        business: Business,
        transcript: str,
        purpose: str,
        issue_title: str,
        issue_details: str = "",
        factual_basis: tuple[str, ...] = (),
        preferences: OwnerLifestylePreferences | None = None,
    ) -> AssistantResponse:
        if not isinstance(tenant, TenantContext):
            raise TypeError("An authenticated TenantContext is required.")
        if not isinstance(business, Business):
            raise TypeError("A Business record is required.")
        if tenant.business_id != business.business_id:
            raise PermissionError("Business does not match the authenticated tenant.")

        user_id = tenant.principal.user_id
        call = self._telephony.get_call_session(
            call_session_id=call_session_id,
            business_id=tenant.business_id,
            user_id=user_id,
        )
        if call is None:
            raise PermissionError("Telephone call is not available to this tenant.")
        if call.get("status") != "answered" or not call.get("provider_call_id"):
            raise PermissionError("Telephone conversation requires a verified answered call.")
        if call.get("purpose") != purpose:
            raise PermissionError("Call purpose does not match the recorded call.")

        if preferences is not None:
            if not isinstance(preferences, OwnerLifestylePreferences):
                raise TypeError("Invalid owner lifestyle preferences.")
            if (
                preferences.business_id != tenant.business_id
                or preferences.user_id != user_id
            ):
                raise PermissionError("Owner preferences do not match this tenant.")

        if not isinstance(provider_event_id, str) or not provider_event_id.strip():
            raise ValueError("A genuine provider event ID is required.")
        provider_event_id = provider_event_id.strip()
        if len(provider_event_id) > 256:
            raise ValueError("Provider event ID is too long.")

        if not isinstance(transcript, str) or not transcript.strip():
            raise ValueError("A non-empty speech transcript is required.")
        transcript = transcript.strip()
        if len(transcript) > 12000:
            raise ValueError("Speech transcript is too long.")
        if not isinstance(factual_basis, tuple):
            raise TypeError("factual_basis must be a tuple.")

        payload_sha256 = hashlib.sha256(transcript.encode("utf-8")).hexdigest()
        receipt_created = self._telephony.record_webhook_receipt(
            provider=str(call["provider"]),
            provider_event_id=provider_event_id,
            call_session_id=call_session_id,
            event_type="speech.transcript",
            payload_sha256=payload_sha256,
        )
        if not receipt_created:
            existing_receipt = self._telephony.get_webhook_receipt(
                provider=str(call["provider"]),
                provider_event_id=provider_event_id,
            )
            if (
                existing_receipt is None
                or existing_receipt.get("call_session_id") != call_session_id
                or existing_receipt.get("event_type") != "speech.transcript"
                or existing_receipt.get("payload_sha256") != payload_sha256
                or existing_receipt.get("processing_status") != "processed"
            ):
                raise RuntimeError(
                    "Duplicate or incomplete telephone event rejected; "
                    "the assistant will not repeat its action."
                )

            saved_turns = self._telephony.get_conversation_turns(
                call_session_id=call_session_id,
                business_id=tenant.business_id,
                user_id=user_id,
            )
            owner_turn = next(
                (
                    item for item in saved_turns
                    if item.get("inbound_event_id") == provider_event_id
                    and item.get("speaker") == "owner"
                ),
                None,
            )
            if owner_turn is None:
                raise RuntimeError(
                    "Processed telephone event has no saved owner transcript."
                )

            expected_sequence = int(owner_turn["sequence_no"]) + 1
            assistant_turn = next(
                (
                    item for item in saved_turns
                    if int(item["sequence_no"]) == expected_sequence
                    and item.get("speaker") == "assistant"
                ),
                None,
            )
            if assistant_turn is None:
                raise RuntimeError(
                    "Processed telephone event has no saved assistant response."
                )

            return AssistantResponse(
                business_id=tenant.business_id,
                assistant_name=business.assistant_name,
                message=str(assistant_turn["content"]),
            )

        history, last_sequence = self._load_history(
            call_session_id=call_session_id,
            business_id=tenant.business_id,
            user_id=user_id,
        )
        owner_sequence = last_sequence + 1
        is_first_turn = last_sequence == 0

        if not self._telephony.append_conversation_turn(
            call_session_id=call_session_id,
            business_id=tenant.business_id,
            user_id=user_id,
            sequence_no=owner_sequence,
            speaker="owner",
            content=transcript,
            inbound_event_id=provider_event_id,
        ):
            raise RuntimeError("Telephone turn sequence changed; retry from the saved call history.")

        history = history.append(
            ConversationTurn(
                business_id=tenant.business_id,
                role=ConversationRole.USER,
                content=transcript,
            )
        )

        telephone_context = TelephoneConversationContext(
            call_session_id=call_session_id,
            business_id=tenant.business_id,
            business_name=business.name,
            assistant_name=business.assistant_name,
            purpose=purpose,
            issue_title=issue_title,
            issue_details=issue_details,
            factual_basis=factual_basis,
            is_opening_turn=is_first_turn,
        )

        response = self._orchestrator.handle(
            AssistantMessage(
                business_id=tenant.business_id,
                content=transcript,
            ),
            tenant=tenant,
            conversation_history=history,
            channel="telephone",
            integration="telephony",
            preferred_form_of_address=(
                preferences.preferred_form_of_address
                if preferences is not None
                and preferences.preferred_form_of_address
                else None
            ),
            telephone_context=telephone_context,
        )

        if not isinstance(response, AssistantResponse):
            raise TypeError("AssistantOrchestrator returned an invalid response.")
        if response.business_id != tenant.business_id:
            raise PermissionError("Assistant response belongs to another business.")
        if not isinstance(response.message, str) or not response.message.strip():
            raise RuntimeError("Assistant returned an empty telephone response.")

        assistant_sequence = owner_sequence + 1
        if not self._telephony.append_conversation_turn(
            call_session_id=call_session_id,
            business_id=tenant.business_id,
            user_id=user_id,
            sequence_no=assistant_sequence,
            speaker="assistant",
            content=response.message,
        ):
            raise RuntimeError("Could not persist the assistant's telephone response.")

        if not self._telephony.finish_webhook_receipt(
            provider=str(call["provider"]),
            provider_event_id=provider_event_id,
            processing_status="processed",
        ):
            raise RuntimeError("Could not finalize the telephone webhook receipt.")

        return response
