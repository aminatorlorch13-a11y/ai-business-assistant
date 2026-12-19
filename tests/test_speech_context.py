import pytest

from app.assistant.speech_context import infer_speech_direction
from app.assistant.speech_direction import SpeechDirection


def test_congratulations_receive_excited_delivery():
    result = infer_speech_direction("Congratulations! You did it.")

    assert result == SpeechDirection(emotion="excited")


def test_empathy_uses_soft_delivery():
    result = infer_speech_direction("I'm sorry. That sounds difficult.")

    assert result == SpeechDirection(
        emotion="empathetic",
        delivery="soft",
    )


def test_serious_safety_language_takes_priority():
    result = infer_speech_direction(
        "Congratulations, but this is an important safety issue."
    )

    assert result == SpeechDirection(emotion="serious")


def test_humour_can_receive_amused_delivery():
    result = infer_speech_direction("Haha, that's funny!")

    assert result == SpeechDirection(emotion="amused")


def test_curious_language_receives_curious_delivery():
    result = infer_speech_direction("Good question. Let's explore it.")

    assert result == SpeechDirection(emotion="curious")


def test_ordinary_response_remains_unchanged():
    assert infer_speech_direction("Your order has been received.") is None


def test_empty_response_has_no_inferred_direction():
    assert infer_speech_direction("   ") is None


def test_non_string_response_is_rejected():
    with pytest.raises(TypeError):
        infer_speech_direction(None)
