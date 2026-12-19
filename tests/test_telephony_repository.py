from app.persistence.database import SQLiteDatabase, SCHEMA_VERSION
from app.persistence.telephony_repository import SQLiteTelephonyRepository


def test_telephony_schema_and_shared_number_persistence(tmp_path):
    database = SQLiteDatabase(tmp_path / "telephony.sqlite3")
    database.initialize()
    repository = SQLiteTelephonyRepository(database)

    assert SCHEMA_VERSION == 47
    with database.connection() as db:
        version = int(db.execute("SELECT value FROM persistence_metadata WHERE key = 'schema_version'").fetchone()[0])
        columns = {
            row["name"]
            for row in db.execute(
                "PRAGMA table_info(telephony_conversation_turns)"
            ).fetchall()
        }

    assert version == SCHEMA_VERSION
    assert "inbound_event_id" in columns
    assert repository.get_shared_number() is None

    repository.register_shared_number(
        provider="test_provider",
        provider_number_id="test-only-number",
        phone_number_e164="+15551234567",
        status="active",
    )

    number = repository.get_shared_number()
    assert number["provider"] == "test_provider"
    assert number["provider_number_id"] == "test-only-number"
    assert number["phone_number_e164"] == "+15551234567"
    assert number["status"] == "active"


def test_duplicate_inbound_event_cannot_create_another_owner_turn(tmp_path):
    database = SQLiteDatabase(tmp_path / "telephony-events.sqlite3")
    database.initialize()
    repository = SQLiteTelephonyRepository(database)

    with database.transaction() as db:
        db.execute(
            "INSERT INTO businesses VALUES (?, ?, ?, ?, ?)",
            ("business-test", "Test Business", "Test Owner", "Test Assistant", "female"),
        )
        db.execute(
            "INSERT INTO users VALUES (?, ?, ?)",
            ("owner-test", "Test Owner", "owner-test@example.invalid"),
        )

    repository.register_shared_number(
        provider="test_provider",
        provider_number_id="test-only-number",
        phone_number_e164="+15551234567",
        status="active",
    )

    call_id = repository.create_call_session(
        business_id="business-test",
        user_id="owner-test",
        provider="test_provider",
        direction="outbound",
        purpose="attention_escalation",
        idempotency_key="test-escalation-1",
        source_number_e164="+15551234567",
        destination_number_e164="+15557654321",
    )

    first = repository.append_conversation_turn(
        call_session_id=call_id,
        business_id="business-test",
        user_id="owner-test",
        sequence_no=1,
        speaker="owner",
        content="I understand the issue.",
        inbound_event_id="provider-event-1",
    )
    duplicate = repository.append_conversation_turn(
        call_session_id=call_id,
        business_id="business-test",
        user_id="owner-test",
        sequence_no=2,
        speaker="owner",
        content="Duplicate delivery must not be processed.",
        inbound_event_id="provider-event-1",
    )

    assert first is True
    assert duplicate is False

    turns = repository.get_conversation_turns(
        call_session_id=call_id,
        business_id="business-test",
        user_id="owner-test",
    )
    assert len(turns) == 1
    assert turns[0]["content"] == "I understand the issue."

    assert repository.get_call_session(
        call_session_id=call_id,
        business_id="another-business",
        user_id="owner-test",
    ) is None



def test_call_status_transitions_reject_backward_and_terminal_changes(tmp_path):
    database = SQLiteDatabase(tmp_path / "telephony-status.sqlite3")
    database.initialize()
    repository = SQLiteTelephonyRepository(database)

    with database.transaction() as db:
        db.execute(
            "INSERT INTO businesses VALUES (?, ?, ?, ?, ?)",
            ("business-status", "Status Business", "Owner", "Assistant", "female"),
        )
        db.execute(
            "INSERT INTO users VALUES (?, ?, ?)",
            ("owner-status", "Owner", "owner-status@example.invalid"),
        )

    repository.register_shared_number(
        provider="test_provider",
        provider_number_id="test-status-number",
        phone_number_e164="+15551234567",
        status="active",
    )
    call_id = repository.create_call_session(
        business_id="business-status",
        user_id="owner-status",
        provider="test_provider",
        direction="outbound",
        purpose="attention_escalation",
        idempotency_key="status-test-1",
        source_number_e164="+15551234567",
        destination_number_e164="+15557654321",
    )

    assert repository.attach_provider_call(
        call_session_id=call_id,
        provider_call_id="provider-call-status",
    )
    assert repository.update_call_status(
        provider="test_provider",
        provider_call_id="provider-call-status",
        status="ringing",
    )
    assert repository.update_call_status(
        provider="test_provider",
        provider_call_id="provider-call-status",
        status="answered",
    )
    assert repository.update_call_status(
        provider="test_provider",
        provider_call_id="provider-call-status",
        status="ringing",
    ) is False
    assert repository.update_call_status(
        provider="test_provider",
        provider_call_id="provider-call-status",
        status="completed",
    )
    assert repository.update_call_status(
        provider="test_provider",
        provider_call_id="provider-call-status",
        status="answered",
    ) is False



def test_call_acknowledgement_requires_an_answered_call(tmp_path):
    database = SQLiteDatabase(tmp_path / "telephony-ack.sqlite3")
    database.initialize()
    repository = SQLiteTelephonyRepository(database)

    with database.transaction() as db:
        db.execute(
            "INSERT INTO businesses VALUES (?, ?, ?, ?, ?)",
            ("business-ack", "Acknowledgement Business", "Owner", "Assistant", "female"),
        )
        db.execute(
            "INSERT INTO users VALUES (?, ?, ?)",
            ("owner-ack", "Owner", "owner-ack@example.invalid"),
        )

    repository.register_shared_number(
        provider="test_provider",
        provider_number_id="test-ack-number",
        phone_number_e164="+15551234567",
        status="active",
    )
    call_id = repository.create_call_session(
        business_id="business-ack",
        user_id="owner-ack",
        provider="test_provider",
        direction="outbound",
        purpose="attention_escalation",
        idempotency_key="ack-test-1",
        source_number_e164="+15551234567",
        destination_number_e164="+15557654321",
    )

    assert repository.acknowledge_call(
        call_session_id=call_id,
        business_id="business-ack",
        user_id="owner-ack",
        method="authenticated_voice",
    ) is False

    assert repository.attach_provider_call(
        call_session_id=call_id,
        provider_call_id="provider-call-ack",
    )
    assert repository.update_call_status(
        provider="test_provider",
        provider_call_id="provider-call-ack",
        status="answered",
    )
    assert repository.acknowledge_call(
        call_session_id=call_id,
        business_id="business-ack",
        user_id="owner-ack",
        method="authenticated_voice",
    ) is True


def test_webhook_receipt_is_idempotent_and_retrievable(tmp_path):
    import hashlib

    database = SQLiteDatabase(tmp_path / "telephony-webhook.sqlite3")
    database.initialize()
    repository = SQLiteTelephonyRepository(database)

    with database.transaction() as db:
        db.execute(
            "INSERT INTO businesses VALUES (?, ?, ?, ?, ?)",
            ("business-hook", "Webhook Business", "Owner", "Assistant", "female"),
        )
        db.execute(
            "INSERT INTO users VALUES (?, ?, ?)",
            ("owner-hook", "Owner", "owner-hook@example.invalid"),
        )

    repository.register_shared_number(
        provider="test_provider",
        provider_number_id="test-hook-number",
        phone_number_e164="+15551234567",
        status="active",
    )
    call_id = repository.create_call_session(
        business_id="business-hook",
        user_id="owner-hook",
        provider="test_provider",
        direction="outbound",
        purpose="attention_escalation",
        idempotency_key="webhook-test-1",
        source_number_e164="+15551234567",
        destination_number_e164="+15557654321",
    )

    digest = hashlib.sha256(b"Owner transcript").hexdigest()
    receipt = {
        "provider": "test_provider",
        "provider_event_id": "event-hook-1",
        "call_session_id": call_id,
        "event_type": "speech.transcript",
        "payload_sha256": digest,
    }

    assert repository.record_webhook_receipt(**receipt) is True
    assert repository.record_webhook_receipt(**receipt) is False

    saved = repository.get_webhook_receipt(
        provider="test_provider",
        provider_event_id="event-hook-1",
    )
    assert saved["call_session_id"] == call_id
    assert saved["payload_sha256"] == digest
    assert saved["processing_status"] == "received"

    assert repository.finish_webhook_receipt(
        provider="test_provider",
        provider_event_id="event-hook-1",
        processing_status="processed",
    ) is True
    assert repository.finish_webhook_receipt(
        provider="test_provider",
        provider_event_id="event-hook-1",
        processing_status="rejected",
    ) is False

    saved = repository.get_webhook_receipt(
        provider="test_provider",
        provider_event_id="event-hook-1",
    )
    assert saved["processing_status"] == "processed"


def _dispatch_repository(tmp_path, name):
    database = SQLiteDatabase(tmp_path / name)
    database.initialize()
    repository = SQLiteTelephonyRepository(database)
    with database.transaction() as db:
        db.execute(
            "INSERT INTO businesses VALUES (?, ?, ?, ?, ?)",
            ("dispatch-business", "Dispatch Business", "Owner", "Assistant", "female"),
        )
        db.execute(
            "INSERT INTO users VALUES (?, ?, ?)",
            ("dispatch-owner", "Owner", "dispatch-owner@example.invalid"),
        )
    repository.register_shared_number(
        provider="test_provider",
        provider_number_id="dispatch-test-number",
        phone_number_e164="+15551234567",
        status="active",
    )
    call_id = repository.create_call_session(
        business_id="dispatch-business",
        user_id="dispatch-owner",
        provider="test_provider",
        direction="outbound",
        purpose="attention_escalation",
        idempotency_key=f"dispatch-{name}",
        source_number_e164="+15551234567",
        destination_number_e164="+15557654321",
    )
    return database, repository, call_id


def test_dispatch_claim_can_be_recovered_before_provider_request(tmp_path):
    database, repository, call_id = _dispatch_repository(
        tmp_path, "dispatch-reclaim.sqlite3"
    )
    first = repository.claim_next_call_for_dispatch(worker_id="worker-one")
    assert first is not None
    assert first["call_session_id"] == call_id

    with database.transaction() as db:
        db.execute(
            "UPDATE telephony_call_sessions SET dispatch_lease_until = '2000-01-01T00:00:00+00:00' WHERE call_session_id = ?",
            (call_id,),
        )

    recovered = repository.recover_expired_call_dispatches()
    assert recovered == {"marked_unknown": 0, "released_unstarted": 1}

    second = repository.claim_next_call_for_dispatch(worker_id="worker-two")
    assert second is not None
    assert second["call_session_id"] == call_id
    assert second["dispatch_claim_token"] != first["dispatch_claim_token"]
    assert repository.mark_call_dispatch_started(
        call_session_id=call_id,
        claim_token=second["dispatch_claim_token"],
    )
    assert repository.attach_provider_call(
        call_session_id=call_id,
        provider_call_id="provider-dispatch-reclaimed",
        claim_token=second["dispatch_claim_token"],
    )
    saved = repository.get_call_session(
        call_session_id=call_id,
        business_id="dispatch-business",
        user_id="dispatch-owner",
    )
    assert saved["status"] == "initiated"
    assert saved["provider_call_id"] == "provider-dispatch-reclaimed"


def test_uncertain_provider_dispatch_is_never_retried(tmp_path):
    database, repository, call_id = _dispatch_repository(
        tmp_path, "dispatch-unknown.sqlite3"
    )
    claimed = repository.claim_next_call_for_dispatch(worker_id="worker-one")
    assert claimed is not None
    token = claimed["dispatch_claim_token"]
    assert repository.mark_call_dispatch_started(
        call_session_id=call_id,
        claim_token=token,
    )

    with database.transaction() as db:
        db.execute(
            "UPDATE telephony_call_sessions SET dispatch_lease_until = '2000-01-01T00:00:00+00:00' WHERE call_session_id = ?",
            (call_id,),
        )

    recovered = repository.recover_expired_call_dispatches()
    assert recovered == {"marked_unknown": 1, "released_unstarted": 0}
    assert repository.claim_next_call_for_dispatch(worker_id="worker-two") is None
    assert not repository.attach_provider_call(
        call_session_id=call_id,
        provider_call_id="must-not-attach",
        claim_token=token,
    )
    saved = repository.get_call_session(
        call_session_id=call_id,
        business_id="dispatch-business",
        user_id="dispatch-owner",
    )
    assert saved["status"] == "unknown"
    assert saved["provider_status"] == "dispatch_outcome_unknown"


def test_outbound_worker_dispatches_claimed_call_and_persists_provider_id(tmp_path):
    from app.voice.outbound_call_worker import OutboundCallDispatchWorker

    _, repository, call_id = _dispatch_repository(
        tmp_path, "worker-dispatch.sqlite3"
    )
    dispatched = []

    def provider_dispatch(call):
        dispatched.append(call["call_session_id"])
        return "real-provider-call-id-from-test-adapter"

    worker = OutboundCallDispatchWorker(
        repository=repository,
        provider_dispatch=provider_dispatch,
        worker_id="telephone-worker-test",
    )

    assert worker.run_once() is True
    assert dispatched == [call_id]
    saved = repository.get_call_session(
        call_session_id=call_id,
        business_id="dispatch-business",
        user_id="dispatch-owner",
    )
    assert saved["status"] == "initiated"
    assert saved["provider_call_id"] == "real-provider-call-id-from-test-adapter"
    assert worker.run_once() is False


def test_outbound_worker_does_not_retry_uncertain_provider_result(tmp_path):
    from app.voice.outbound_call_worker import OutboundCallDispatchWorker

    database, repository, call_id = _dispatch_repository(
        tmp_path, "worker-uncertain.sqlite3"
    )
    attempts = []

    def uncertain_provider_dispatch(call):
        attempts.append(call["call_session_id"])
        raise TimeoutError("Provider response timed out.")

    worker = OutboundCallDispatchWorker(
        repository=repository,
        provider_dispatch=uncertain_provider_dispatch,
        worker_id="telephone-worker-uncertain",
    )

    assert worker.run_once() is True
    assert attempts == [call_id]

    with database.transaction() as db:
        db.execute(
            "UPDATE telephony_call_sessions "
            "SET dispatch_lease_until = '2000-01-01T00:00:00+00:00' "
            "WHERE call_session_id = ?",
            (call_id,),
        )

    assert worker.run_once() is False
    assert attempts == [call_id]
    saved = repository.get_call_session(
        call_session_id=call_id,
        business_id="dispatch-business",
        user_id="dispatch-owner",
    )
    assert saved["status"] == "unknown"
