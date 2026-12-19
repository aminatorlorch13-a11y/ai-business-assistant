from __future__ import annotations

import base64
import binascii
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


class TelnyxWebhookSignatureError(PermissionError):
    """A Telnyx webhook could not be authenticated."""


def verify_telnyx_webhook(
    *,
    raw_body: bytes,
    signature: str,
    timestamp: str,
    public_key: str,
    tolerance_seconds: int = 300,
) -> None:
    if not isinstance(raw_body, bytes):
        raise TypeError("raw_body must be bytes.")
    if not isinstance(public_key, str) or not public_key.strip():
        raise TelnyxWebhookSignatureError("Webhook verification is not configured.")
    if not isinstance(signature, str) or not signature.strip():
        raise TelnyxWebhookSignatureError("Missing webhook signature.")
    if not isinstance(timestamp, str) or not timestamp.isdigit():
        raise TelnyxWebhookSignatureError("Invalid webhook timestamp.")
    if isinstance(tolerance_seconds, bool) or not isinstance(tolerance_seconds, int) or tolerance_seconds < 1:
        raise ValueError("tolerance_seconds must be a positive integer.")

    if abs(int(time.time()) - int(timestamp)) > tolerance_seconds:
        raise TelnyxWebhookSignatureError("Webhook timestamp is outside the accepted window.")

    try:
        key_bytes = base64.b64decode(public_key.strip(), validate=True)
        try:
            key = serialization.load_pem_public_key(key_bytes)
        except ValueError:
            key = Ed25519PublicKey.from_public_bytes(key_bytes)
        if not isinstance(key, Ed25519PublicKey):
            raise TelnyxWebhookSignatureError("Configured webhook key is not Ed25519.")
        signature_bytes = base64.b64decode(signature.strip(), validate=True)
    except (ValueError, TypeError, binascii.Error) as exc:
        raise TelnyxWebhookSignatureError("Invalid webhook key or signature encoding.") from exc

    if len(signature_bytes) != 64:
        raise TelnyxWebhookSignatureError("Invalid webhook signature length.")

    signed_payload = timestamp.encode("ascii") + b"|" + raw_body
    try:
        key.verify(signature_bytes, signed_payload)
    except InvalidSignature as exc:
        raise TelnyxWebhookSignatureError("Webhook signature verification failed.") from exc
