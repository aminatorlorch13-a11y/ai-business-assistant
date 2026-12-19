from __future__ import annotations

from dataclasses import dataclass

from app.assistant.ai_capability_request import AICapabilityRequest
from app.assistant.speech_direction import SpeechDirection, VocalizationEvent


@dataclass(frozen=True)
class AIResult:
    """
    Structured result produced at the AI application boundary.

    This object separates natural-language conversation from executable
    capability proposals.

    The AI may provide:
    - a conversational response, and/or
    - one or more untrusted capability requests.

    Capability requests are proposals only. They do not grant authorization,
    identify a tenant, select handlers, or report execution success.
    """

    response: str | None = None
    capability_requests: tuple[AICapabilityRequest, ...] = ()
    speech_direction: SpeechDirection | None = None
    vocalizations: tuple[VocalizationEvent, ...] = ()

    def __post_init__(self) -> None:
        if self.response is not None:
            if not isinstance(self.response, str):
                raise TypeError("response must be a string or None.")
            normalized_response = self.response.strip()
            if not normalized_response:
                raise ValueError("response must be non-empty when provided.")
            object.__setattr__(self, "response", normalized_response)

        if self.speech_direction is not None and not isinstance(
            self.speech_direction, SpeechDirection
        ):
            raise TypeError('speech_direction must be SpeechDirection or None.')

        if not isinstance(self.vocalizations, tuple):
            raise TypeError('vocalizations must be a tuple.')

        for event in self.vocalizations:
            if not isinstance(event, VocalizationEvent):
                raise TypeError(
                    'vocalizations must contain only VocalizationEvent objects.'
                )
            if self.response is None:
                raise ValueError(
                    'Vocalization position must be within a provided response.'
                )
            if event.position > len(self.response):
                raise ValueError(
                    'Vocalization position must be within a provided response.'
                )

        if any(
            a.position > b.position
            for a, b in zip(self.vocalizations, self.vocalizations[1:])
        ):
            raise ValueError('Vocalizations must be ordered by position.')

        if not isinstance(self.capability_requests, tuple):
            raise TypeError("capability_requests must be a tuple.")

        for request in self.capability_requests:
            if not isinstance(request, AICapabilityRequest):
                raise TypeError(
                    "capability_requests must contain only "
                    "AICapabilityRequest objects."
                )

        if self.response is None and not self.capability_requests:
            raise ValueError(
                "AIResult must contain a response or at least one "
                "capability request."
            )
