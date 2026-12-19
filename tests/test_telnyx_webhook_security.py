import base64

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.voice import telnyx_webhook_security as security


def signed_request(private_key, body, timestamp):
    message = str(timestamp).encode("ascii") + b"|" + body
    signature = base64.b64encode(private_key.sign(message)).decode("ascii")
    public_key = base64.b64encode(
        private_key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
    ).decode("ascii")
    return signature, public_key


def test_valid_telnyx_signature_is_accepted(monkeypatch):
    now = 1_800_000_000
    monkeypatch.setattr(security.time, "time", lambda: now)
    private_key = Ed25519PrivateKey.generate()
    body = b'{"data":{"event_type":"call.answered"}}'
    signature, public_key = signed_request(private_key, body, now)

    security.verify_telnyx_webhook(
        raw_body=body,
        signature=signature,
        timestamp=str(now),
        public_key=public_key,
    )


def test_forged_telnyx_signature_is_rejected(monkeypatch):
    now = 1_800_000_000
    monkeypatch.setattr(security.time, "time", lambda: now)
    private_key = Ed25519PrivateKey.generate()
    body = b'{"data":{"event_type":"call.answered"}}'
    signature, public_key = signed_request(private_key, body, now)

    with pytest.raises(security.TelnyxWebhookSignatureError):
        security.verify_telnyx_webhook(
            raw_body=body + b" ",
            signature=signature,
            timestamp=str(now),
            public_key=public_key,
        )


def test_expired_telnyx_timestamp_is_rejected(monkeypatch):
    now = 1_800_000_000
    monkeypatch.setattr(security.time, "time", lambda: now)
    private_key = Ed25519PrivateKey.generate()
    body = b'{"data":{"event_type":"call.answered"}}'
    signature, public_key = signed_request(private_key, body, now - 301)

    with pytest.raises(security.TelnyxWebhookSignatureError):
        security.verify_telnyx_webhook(
            raw_body=body,
            signature=signature,
            timestamp=str(now - 301),
            public_key=public_key,
        )
