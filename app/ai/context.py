from app.assistant.conversation import ConversationHistory
from app.automation.context import AutomationContext
from app.memory.context import MemoryContext
from app.assistant.telephone_context import TelephoneConversationContext


class AIContext:
    """Controlled immutable-by-convention context supplied to an AI provider."""

    def __init__(
        self,
        memory_context: MemoryContext,
        conversation_history: ConversationHistory | None = None,
        automation_context: AutomationContext | None = None,
        query: str | None = None,
        preferred_form_of_address: str | None = None,
        generation_temperature: float = 0.0,
        telephone_context: TelephoneConversationContext | None = None,
    ) -> None:
        if not isinstance(memory_context, MemoryContext):
            raise TypeError("memory_context must be a MemoryContext.")

        if conversation_history is not None and not isinstance(
            conversation_history,
            ConversationHistory,
        ):
            raise TypeError(
                "conversation_history must be a ConversationHistory or None."
            )

        if automation_context is not None and not isinstance(
            automation_context,
            AutomationContext,
        ):
            raise TypeError(
                "automation_context must be an AutomationContext or None."
            )

        if query is not None and not isinstance(query, str):
            raise TypeError("query must be a string or None.")
        if preferred_form_of_address is not None and not isinstance(preferred_form_of_address, str):
            raise TypeError("preferred_form_of_address must be a string or None.")
        if preferred_form_of_address is not None and len(preferred_form_of_address) > 40:
            raise ValueError("preferred_form_of_address is too long.")

        if (
            isinstance(generation_temperature, bool)
            or not isinstance(generation_temperature, (int, float))
            or not 0.0 <= generation_temperature <= 2.0
        ):
            raise ValueError("generation_temperature must be between 0 and 2.")
        if telephone_context is not None and not isinstance(
            telephone_context, TelephoneConversationContext
        ):
            raise TypeError(
                "telephone_context must be a TelephoneConversationContext or None."
            )
        business_id = memory_context.business_id
        if (
            telephone_context is not None
            and telephone_context.business_id != business_id
        ):
            raise ValueError(
                "Telephone context does not belong to the memory context business."
            )

        if conversation_history is None:
            conversation_history = ConversationHistory(
                business_id=business_id,
            )

        if conversation_history.business_id != business_id:
            raise ValueError(
                "Conversation history does not belong to the memory context business."
            )

        if (
            automation_context is not None
            and automation_context.business_id != business_id
        ):
            raise ValueError(
                "Automation context does not belong to the memory context business."
            )

        self._memory_context = memory_context
        self._conversation_history = conversation_history
        self._automation_context = automation_context
        self._query = query
        self._preferred_form_of_address = preferred_form_of_address.strip() if preferred_form_of_address else None
        self._generation_temperature = float(generation_temperature)
        self._telephone_context = telephone_context

    @property
    def telephone_context(self) -> TelephoneConversationContext | None:
        """Return tenant-validated telephone facts for this call, if any."""
        return self._telephone_context

    @property
    def generation_temperature(self) -> float:
        """Return the requested creativity setting for this generation."""
        return self._generation_temperature

    @property
    def preferred_form_of_address(self) -> str | None:
        """Return the authenticated owner's saved form of address, if supplied."""
        return self._preferred_form_of_address

    @property
    def query(self) -> str | None:
        """Return the current request used for context retrieval."""
        return self._query

    @property
    def memory_context(self) -> MemoryContext:
        """Return the controlled memory context."""
        return self._memory_context

    @property
    def memory_text(self) -> str:
        """Return formatted memory context for AI consumption."""
        return self._memory_context.as_text()

    @property
    def conversation_history(self) -> ConversationHistory:
        """Return the bounded prior conversational history."""
        return self._conversation_history

    @property
    def automation_context(self) -> AutomationContext | None:
        """Return trusted automation context when supplied."""
        return self._automation_context
