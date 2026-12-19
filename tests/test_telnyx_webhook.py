import base64
import json
import time

from flask import Flask
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.persistence.database import SQLiteDatabase
from app.persistence.telephony_repository import SQLiteTelephonyRepository
from app.voice.telnyx_webhook import create_telnyx_webhook_blueprint


def setup_webhook(tmp_path):
    database = SQLiteDatabase(tmp_path / "telnyx-webhook.sqlite3")
    database.initialize()
    repository = SQLiteTelephonyRepository(database)

    with database.transaction() as db:
        db.execute(
            "INSERT INTO businesses VALUES (?, ?, ?, ?, ?)",
            ("business-telnyx", "Test Business", "Owner", "Assistant", "female"),
        )
        db.execute(
            "INSERT INTO users VALUES (?, ?, ?)",
            ("owner-telnyx", "Owner", "owner@example.invalid"),
        )

    source = "+27821234567"
    destination = "+27829876543"
    repository.register_shared_number(
        provider="telnyx",
        provider_number_id="test-number",
        phone_number_e164=source,
        status="active",
    )
    call_id = repository.create_call_session(
        business_id="business-telnyx",
        user_id="owner-telnyx",
        provider="telnyx",
        direction="outbound",
        purpose="attention_escalation",
        idempotency_key="telnyx-webhook-test",
        source_number_e164=source,
        destination_number_e164=destination,
    )

    with database.transaction() as db:
        db.execute(
            """UPDATE telephony_call_sessions
               SET dispatch_started_at = ?
               WHERE call_session_id = ?""",
            ("2026-11-22T12:00:00+00:00", call_id),
        )

    private_key = Ed25519PrivateKey.generate()
    public_key = base64.b64encode(
        private_key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
    ).decode("ascii")

    app = Flask(__name__)
    app.register_blueprint(
        create_telnyx_webhook_blueprint(
            repository=repository,
            public_key=public_key,
        )
    )
    return app.test_client(), repository, private_key, call_id, source, destination


def send_event(client, private_key, call_id, source, destination, event_id, event_type):
    payload = {
        "data": {
            "id": event_id,
            "event_type": event_type,
            "payload": {
                "call_control_id": "telnyx-call-control-123",
                "client_state": base64.b64encode(call_id.encode()).decode(),
                "from": source,
                "to": destination,
            },
        }
    }
    raw_body = json.dumps(payload, separators=(",", ":")).encode()
    timestamp = str(int(time.time()))
    signed = timestamp.encode() + b"|" + raw_body
    signature = base64.b64encode(private_key.sign(signed)).decode()
    return client.post(
        "/webhooks/telnyx/voice",
        data=raw_body,
        headers={
            "Content-Type": "application/json",
            "telnyx-signature-ed25519": signature,
            "telnyx-timestamp": timestamp,
        },
    )


def test_telnyx_webhook_links_call_and_processes_lifecycle(tmp_path):
    client, repository, key, call_id, source, destination = setup_webhook(tmp_path)

    for event_id, event_type, expected_status in (
        ("event-1", "call.initiated", "initiated"),
        ("event-2", "call.ringing", "ringing"),
        ("event-3", "call.answered", "answered"),
    ):
        response = send_event(
            client, key, call_id, source, destination, event_id, event_type
        )
        assert response.status_code == 200, response.get_json()
        call = repository.get_call_session(
            call_session_id=call_id,
            business_id="business-telnyx",
            user_id="owner-telnyx",
        )
        assert call["status"] == expected_status
        assert call["provider_call_id"] == "telnyx-call-control-123"


def test_telnyx_webhook_duplicate_event_is_idempotent(tmp_path):
    client, repository, key, call_id, source, destination = setup_webhook(tmp_path)

    first = send_event(
        client, key, call_id, source, destination, "event-duplicate", "call.initiated"
    )
    second = send_event(
        client, key, call_id, source, destination, "event-duplicate", "call.initiated"
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.get_json()["status"] == "duplicate"
    turns = repository.get_conversation_turns(
        call_session_id=call_id,
        business_id="business-telnyx",
        user_id="owner-telnyx",
    )
    assert turns == []
