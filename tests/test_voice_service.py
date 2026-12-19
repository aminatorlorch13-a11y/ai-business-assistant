import pytest

from app.assistant.response import AssistantResponse
from app.models.voice import VoiceConfiguration
from app.voice.request import SpeechRequest, VocalizationEvent
from app.assistant.speech_direction import SpeechDirection
from app.voice.service import VoiceService


def make_response(
    message: str = "Good morning. You have three important tasks.",
    should_speak: bool = True,
) -> AssistantResponse:
    return AssistantResponse(
        business_id="business-001",
        assistant_name="OwnerChosenName",
        message=message,
        should_speak=should_speak,
    )


def make_configuration(
    voice: str = "female",
    speed: float = 1.0,
) -> VoiceConfiguration:
    return VoiceConfiguration(
        voice=voice,
        speed=speed,
    )


def test_voice_service_creates_speech_request():
    service = VoiceService()

    response = make_response()
    configuration = make_configuration()

    request = service.create_speech_request(
        response,
        configuration,
    )

    assert request == SpeechRequest(
        text=response.message,
        voice="female",
    )


def test_voice_service_rejects_response_that_should_not_be_spoken():
    service = VoiceService()

    response = make_response(
        message="This should remain silent.",
        should_speak=False,
    )
    configuration = make_configuration()

    with pytest.raises(ValueError, match="should not be spoken"):
        service.create_speech_request(
            response,
            configuration,
        )


def test_voice_service_rejects_invalid_response():
    service = VoiceService()
    configuration = make_configuration()

    with pytest.raises(TypeError, match="response"):
        service.create_speech_request(
            object(),
            configuration,
        )


def test_voice_service_rejects_invalid_configuration():
    service = VoiceService()
    response = make_response()

    with pytest.raises(TypeError, match="configuration"):
        service.create_speech_request(
            response,
            object(),
        )


def test_voice_service_rejects_unknown_voice():
    service = VoiceService()
    response = make_response()

    with pytest.raises(ValueError, match="voice"):
        service.create_speech_request(
            response,
            VoiceConfiguration(voice="robot"),
        )



def test_voice_service_forwards_speech_direction_and_vocalizations():
    response = AssistantResponse(
        business_id="business-001",
        assistant_name="OwnerChosenName",
        message="That is wonderful! I am glad you are here.",
        speech_direction=SpeechDirection(
            emotion="excited",
            delivery="soft",
            pitch=1.5,
        ),
        vocalizations=(
            VocalizationEvent("chuckle", 0, "mild"),
            VocalizationEvent("sigh", 20),
        ),
    )

    request = VoiceService().create_speech_request(
        response,
        make_configuration(),
    )

    assert request.emotion == "excited"
    assert request.delivery == "soft"
    assert request.pitch == 1.5
    assert request.vocalizations == response.vocalizations


def test_assistant_response_rejects_vocalization_beyond_message():
    with pytest.raises(ValueError, match="message length"):
        AssistantResponse(
            business_id="business-001",
            assistant_name="OwnerChosenName",
            message="Hello.",
            vocalizations=(VocalizationEvent("laugh", 100),),
        )


def test_assistant_response_rejects_unordered_vocalizations():
    with pytest.raises(ValueError, match="ordered"):
        AssistantResponse(
            business_id="business-001",
            assistant_name="OwnerChosenName",
            message="Hello there. Goodbye.",
            vocalizations=(
                VocalizationEvent("laugh", 10),
                VocalizationEvent("sigh", 2),
            ),
        )
