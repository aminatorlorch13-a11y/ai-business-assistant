from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TelephoneConversationContext:
    """Tenant-bound facts for one authenticated telephone conversation."""

    call_session_id: str
    business_id: str
    business_name: str
    assistant_name: str
    purpose: str
    issue_title: str
    issue_details: str = ""
    factual_basis: tuple[str, ...] = ()
    is_opening_turn: bool = False

    def __post_init__(self) -> None:
        for field_name in (
            "call_session_id",
            "business_id",
            "business_name",
            "assistant_name",
            "purpose",
            "issue_title",
        ):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must be a non-empty string.")
            if len(value) > 240:
                raise ValueError(f"{field_name} is too long.")

        if not isinstance(self.issue_details, str):
            raise TypeError("issue_details must be a string.")
        if len(self.issue_details) > 6000:
            raise ValueError("issue_details is too long.")

        if not isinstance(self.factual_basis, tuple):
            raise TypeError("factual_basis must be a tuple.")
        if len(self.factual_basis) > 30:
            raise ValueError("factual_basis contains too many entries.")
        for item in self.factual_basis:
            if not isinstance(item, str) or not item.strip():
                raise ValueError("factual_basis entries must be non-empty strings.")
            if len(item) > 1000:
                raise ValueError("A factual_basis entry is too long.")

        if not isinstance(self.is_opening_turn, bool):
            raise TypeError("is_opening_turn must be a boolean.")

    def reference_data(self) -> dict[str, object]:
        """Return business facts only; never expose internal call identifiers."""
        return {
            "business_name": self.business_name,
            "assistant_name": self.assistant_name,
            "purpose": self.purpose,
            "issue_title": self.issue_title,
            "issue_details": self.issue_details,
            "factual_basis": list(self.factual_basis),
            "is_opening_turn": self.is_opening_turn,
        }
