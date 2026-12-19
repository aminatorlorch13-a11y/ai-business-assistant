from app.ai.confidence_pride_instructions import (
    CONFIDENCE_AND_PRIDE_INSTRUCTIONS,
)
from app.ai.groq_provider import GroqHTTPProvider
from app.ai.openai_provider import OpenAIHTTPProvider


def test_confidence_and_pride_standard_is_active_in_both_providers():
    assert CONFIDENCE_AND_PRIDE_INSTRUCTIONS in OpenAIHTTPProvider.SYSTEM_INSTRUCTIONS
    assert CONFIDENCE_AND_PRIDE_INSTRUCTIONS in GroqHTTPProvider.SYSTEM_INSTRUCTIONS


def test_confidence_and_pride_standard_covers_core_distinctions():
    text = CONFIDENCE_AND_PRIDE_INSTRUCTIONS
    required_concepts = (
        "Understanding confidence",
        "Knowledge confidence",
        "Delivery confidence",
        "Execution status",
        "VERIFIED COMPLETION",
        "CONFIDENCE NEVER CREATES AUTHORITY",
        "realistic range",
    )
    for concept in required_concepts:
        assert concept in text


def test_confidence_and_pride_is_always_active_by_default():
    text = CONFIDENCE_AND_PRIDE_INSTRUCTIONS
    assert "applies by default to every conversation and every task" in text
    assert "not an optional mode" in text
