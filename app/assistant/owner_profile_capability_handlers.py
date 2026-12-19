from __future__ import annotations

from dataclasses import replace

from app.assistant.capability import Capability
from app.assistant.execution import CapabilityExecutionRequest, CapabilityExecutionResult
from app.owner.models import OwnerLifestylePreferences
from app.owner.repository import SQLiteOwnerLifestyleRepository


class OwnerProfileCapabilityHandlers:
    def __init__(self, repository: SQLiteOwnerLifestyleRepository) -> None:
        if not isinstance(repository, SQLiteOwnerLifestyleRepository):
            raise TypeError("repository must be a SQLiteOwnerLifestyleRepository.")
        self.repository = repository

    def set_preferred_form_of_address(
        self, request: CapabilityExecutionRequest
    ) -> CapabilityExecutionResult:
        if not isinstance(request, CapabilityExecutionRequest):
            raise TypeError("request must be a CapabilityExecutionRequest.")
        if request.capability is not Capability.MEMORY:
            raise PermissionError("Invalid owner profile capability.")
        if request.operation != "set_preferred_form_of_address":
            raise PermissionError("Invalid owner profile operation.")
        if not request.actor_user_id:
            raise PermissionError("Authenticated owner identity is required.")
        if set(request.arguments) != {"form_of_address"}:
            raise ValueError("Provide only the new form of address.")

        value = request.arguments["form_of_address"]
        if not isinstance(value, str):
            raise TypeError("form_of_address must be a string.")
        value = value.strip()
        if len(value) > 40:
            raise ValueError("Form of address must be 40 characters or fewer.")
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("Form of address contains unsupported characters.")

        current = self.repository.get(
            request.business_id, request.actor_user_id
        ) or OwnerLifestylePreferences(
            business_id=request.business_id,
            user_id=request.actor_user_id,
        )
        self.repository.save(
            replace(current, preferred_form_of_address=value)
        )
        verified = self.repository.get(
            request.business_id, request.actor_user_id
        )
        if verified is None or verified.preferred_form_of_address != value:
            raise RuntimeError("Owner preference could not be verified after saving.")

        return CapabilityExecutionResult(
            success=True,
            capability=request.capability,
            operation=request.operation,
            business_id=request.business_id,
            data={"preferred_form_of_address": verified.preferred_form_of_address},
            verification="Preference saved and read back from the owner profile.",
        )
