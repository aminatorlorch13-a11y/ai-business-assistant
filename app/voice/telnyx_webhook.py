from __future__ import annotations

import base64
import hashlib
import json
import os
import re

from flask import Blueprint, current_app, jsonify, request

from app.persistence.telephony_repository import SQLiteTelephonyRepository
from app.voice.telnyx_webhook_security import (
    TelnyxWebhookSignatureError,
    verify_telnyx_webhook,
)

_PROVIDER = "telnyx"
_E164 = re.compile(r"^\+[1-9][0-9]{7,14}$")
_STATUS_BY_EVENT = {
    "call.initiated": "initiated",
    "call.ringing": "ringing",
    "call.answered": "answered",
    "call.hangup": "completed",
}


def _decode_client_state(value: object) -> str | None:
    if not isinstance(value, str) or not value or len(value) > 1024:
        return None
    try:
        decoded = base64.b64decode(value, validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None
    if not decoded or len(decoded) > 256 or any(ord(c) < 32 for c in decoded):
        return None
    return decoded


def create_telnyx_webhook_blueprint(
    *,
    repository: SQLiteTelephonyRepository,
    public_key: str | None = None,
) -> Blueprint:
    if not isinstance(repository, SQLiteTelephonyRepository):
        raise TypeError("repository must be a SQLiteTelephonyRepository.")

    configured_key = public_key if public_key is not None else os.getenv("TELNYX_PUBLIC_KEY", "")
    blueprint = Blueprint("telnyx_voice_webhook", __name__)

    @blueprint.post("/webhooks/telnyx/voice")
    def receive_telnyx_event():
        if not configured_key:
            return jsonify(error="Telnyx webhook verification is not configured."), 503

        raw_body = request.get_data(cache=True, as_text=False)
        try:
            verify_telnyx_webhook(
                raw_body=raw_body,
                signature=request.headers.get("telnyx-signature-ed25519", ""),
                timestamp=request.headers.get("telnyx-timestamp", ""),
                public_key=configured_key,
            )
        except (TelnyxWebhookSignatureError, TypeError, ValueError):
            return jsonify(error="Invalid webhook signature."), 401

        try:
            envelope = json.loads(raw_body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return jsonify(error="Invalid JSON payload."), 400

        if not isinstance(envelope, dict):
            return jsonify(error="Invalid webhook payload."), 400
        data = envelope.get("data")
        if not isinstance(data, dict):
            return jsonify(error="Invalid webhook event."), 400

        event_id = data.get("id")
        event_type = data.get("event_type")
        payload = data.get("payload")
        if (
            not isinstance(event_id, str) or not event_id.strip()
            or len(event_id) > 256
            or not isinstance(event_type, str) or len(event_type) > 128
            or not isinstance(payload, dict)
        ):
            return jsonify(error="Incomplete webhook event."), 400

        # Events unrelated to call lifecycle do not mutate call records.
        target_status = _STATUS_BY_EVENT.get(event_type)
        if target_status is None:
            return jsonify(status="ignored"), 200

        call_control_id = payload.get("call_control_id")
        call_session_id = _decode_client_state(payload.get("client_state"))
        source = payload.get("from")
        destination = payload.get("to")
        if (
            not isinstance(call_control_id, str) or not call_control_id.strip()
            or not call_session_id
            or not isinstance(source, str) or not _E164.fullmatch(source)
            or not isinstance(destination, str) or not _E164.fullmatch(destination)
        ):
            return jsonify(error="Call event is missing required identifiers."), 400

        call = repository.get_call_session_for_webhook(
            call_session_id=call_session_id,
            provider=_PROVIDER,
        )
        if call is None:
            # The event is authenticated but cannot be safely attributed.
            current_app.logger.warning("Ignoring authenticated Telnyx event with no matching call session.")
            return jsonify(status="unmatched"), 202

        if (
            call.get("direction") != "outbound"
            or call.get("source_number_e164") != source
            or call.get("destination_number_e164") != destination
            or (
                call.get("provider_call_id") is not None
                and call.get("provider_call_id") != call_control_id
            )
        ):
            return jsonify(error="Call event does not match its registered session."), 409

        digest = hashlib.sha256(raw_body).hexdigest()
        try:
            inserted = repository.record_webhook_receipt(
                provider=_PROVIDER,
                provider_event_id=event_id,
                call_session_id=call_session_id,
                event_type=event_type,
                payload_sha256=digest,
            )
        except (ValueError, RuntimeError):
            current_app.logger.exception("Could not persist Telnyx webhook receipt.")
            return jsonify(error="Webhook persistence unavailable."), 503

        if not inserted:
            previous = repository.get_webhook_receipt(
                provider=_PROVIDER,
                provider_event_id=event_id,
            )
            if (
                previous is None
                or previous.get("call_session_id") != call_session_id
                or previous.get("event_type") != event_type
                or previous.get("payload_sha256") != digest
            ):
                return jsonify(error="Webhook event identifier conflict."), 409
            if previous.get("processing_status") == "processed":
                return jsonify(status="duplicate"), 200
            if previous.get("processing_status") == "rejected":
                return jsonify(status="rejected"), 200

        try:
            linked = repository.attach_provider_call_from_webhook(
                call_session_id=call_session_id,
                provider_call_id=call_control_id,
            )
            if not linked:
                repository.finish_webhook_receipt(
                    provider=_PROVIDER,
                    provider_event_id=event_id,
                    processing_status="rejected",
                )
                return jsonify(error="Call session is not eligible for this provider event."), 409

            updated = repository.update_call_status(
                provider=_PROVIDER,
                provider_call_id=call_control_id,
                status=target_status,
                provider_status=event_type,
            )
            if not updated:
                repository.finish_webhook_receipt(
                    provider=_PROVIDER,
                    provider_event_id=event_id,
                    processing_status="rejected",
                )
                return jsonify(error="Call status transition was rejected."), 409

            repository.finish_webhook_receipt(
                provider=_PROVIDER,
                provider_event_id=event_id,
                processing_status="processed",
            )
        except Exception:
            # Leave the receipt as received for explicit reconciliation.
            current_app.logger.exception("Telnyx event processing failed; receipt left pending.")
            return jsonify(error="Webhook processing temporarily unavailable."), 503

        return jsonify(status="processed"), 200

    return blueprint
