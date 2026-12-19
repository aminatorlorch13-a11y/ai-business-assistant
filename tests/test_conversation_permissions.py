from app.permissions.conversation import (
    ConsentReply,
    classify_consent_reply,
)


def test_clear_affirmative_replies():
    for message in (
        "yes",
        "Yes please",
        "I agree",
        "I approve",
        "I consent",
        "You have my permission",
        "allow access",
        "go ahead",
        "okay",
    ):
        assert classify_consent_reply(message) is ConsentReply.APPROVE


def test_clear_negative_replies():
    for message in (
        "no",
        "no thanks",
        "not now",
        "I don't agree",
        "I don't approve",
        "I don't consent",
        "I refuse",
        "deny access",
        "cancel",
    ):
        assert classify_consent_reply(message) is ConsentReply.DENY


def test_ambiguous_replies_never_count_as_consent():
    for message in (
        "",
        "maybe",
        "I don't know",
        "what happens if I agree?",
        "yes, but not yet",
        "I have a question",
        "stop accessing my location",
        "turn off weather updates",
    ):
        assert classify_consent_reply(message) is ConsentReply.UNCLEAR


def test_non_string_input_is_unclear():
    assert classify_consent_reply(None) is ConsentReply.UNCLEAR
    assert classify_consent_reply(123) is ConsentReply.UNCLEAR
