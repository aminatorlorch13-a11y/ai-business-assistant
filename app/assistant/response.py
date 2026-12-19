from dataclasses import dataclass

from app.ai.confidence_assessment import ConfidenceAssessment
from app.assistant.speech_direction import SpeechDirection, VocalizationEvent


@dataclass(frozen=True)
class AssistantResponse:
    """A response produced by the business assistant."""

    business_id: str
    assistant_name: str
    message: str
    should_speak: bool = True
    speech_direction: SpeechDirection | None = None
    vocalizations: tuple[VocalizationEvent, ...] = ()
    confidence_assessments: tuple[ConfidenceAssessment, ...] = ()
    confirmation_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.confirmation_ids, tuple):
            raise ValueError("confirmation_ids must be a tuple.")
        if any(
            not isinstance(item, str) or not item.strip()
            for item in self.confirmation_ids
        ):
            raise ValueError("confirmation_ids must contain non-empty strings.")
        if self.speech_direction is not None and not isinstance(
            self.speech_direction, SpeechDirection
        ):
            raise TypeError('speech_direction must be SpeechDirection or None.')
        if not isinstance(self.confidence_assessments, tuple):
            raise ValueError("confidence_assessments must be a tuple.")
        for assessment in self.confidence_assessments:
            if not isinstance(assessment, ConfidenceAssessment):
                raise TypeError("confidence_assessments must contain ConfidenceAssessment instances.")

        if not isinstance(self.vocalizations, tuple):
            raise ValueError("vocalizations must be a tuple.")
        previous_position = -1
        for event in self.vocalizations:
            if not isinstance(event, VocalizationEvent):
                raise TypeError(
                    "vocalizations must contain VocalizationEvent instances."
                )
            if event.position > len(self.message):
                raise ValueError(
                    "A vocalization position cannot exceed the message length."
                )
            if event.position < previous_position:
                raise ValueError("Vocalization events must be ordered by text position.")
            previous_position = event.position

        fields = {
            "business_id": self.business_id,
            "assistant_name": self.assistant_name,
            "message": self.message,
        }

        for field_name, value in fields.items():
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must be a non-empty string.")
