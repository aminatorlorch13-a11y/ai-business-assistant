from __future__ import annotations

from app.assistant.speech_direction import SpeechDirection


def infer_speech_direction(message: str) -> SpeechDirection | None:
    """Infer conservative vocal tone from the assistant's generated response.

    Explicit AI-selected directions take precedence in the orchestrator.
    This function deliberately does not invent non-verbal vocalizations.
    """

    if not isinstance(message, str):
        raise TypeError("message must be a string.")

    text = " ".join(message.casefold().split())
    if not text:
        return None

    serious_cues = (
        "important to note",
        "safety",
        "security",
        "urgent",
        "cannot assist",
        "can't assist",
        "cannot help with",
        "must not",
        "serious risk",
    )
    empathetic_cues = (
        "i'm sorry",
        "im sorry",
        "i am sorry",
        "my condolences",
        "that sounds difficult",
        "that sounds painful",
        "that must be hard",
        "i understand this is difficult",
        "you deserve support",
    )
    excited_cues = (
        "congratulations",
        "well done",
        "you did it",
        "that's amazing",
        "thats amazing",
        "absolutely brilliant",
        "fantastic achievement",
        "proud of you",
    )
    amused_cues = (
        "haha",
        "that's funny",
        "thats funny",
        "😂",
        "🤣",
        "made me laugh",
    )
    curious_cues = (
        "interesting question",
        "good question",
        "let's explore",
        "lets explore",
        "i wonder",
    )

    if any(cue in text for cue in serious_cues):
        return SpeechDirection(emotion="serious")

    if any(cue in text for cue in empathetic_cues):
        return SpeechDirection(emotion="empathetic", delivery="soft")

    if any(cue in text for cue in excited_cues):
        return SpeechDirection(emotion="excited")

    if any(cue in text for cue in amused_cues):
        return SpeechDirection(emotion="amused")

    if any(cue in text for cue in curious_cues):
        return SpeechDirection(emotion="curious")

    return None
