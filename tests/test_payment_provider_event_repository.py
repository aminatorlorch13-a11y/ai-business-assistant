from datetime import datetime, timedelta, timezone

import pytest

from app.payment.event import PaymentProviderEvent
from app.persistence.database import SQLiteDatabase
from app.persistence.payment_provider_event_repository import (
    SQLitePaymentProviderEventRepository,
)


NOW = datetime(2026, 11, 15, 10, 0, tzinfo=timezone.utc)


@pytest.fixture
def setup(tmp_path):
    database_path = tmp_path / "provider-events.sqlite3"
    database = SQLiteDatabase(database_path)
    database.initialize()

    return (
        database_path,
        database,
        SQLitePaymentProviderEventRepository(database),
    )


def make_event(**overrides):
    values = {
        "provider": "provider-a",
        "event_id": "evt-123",
        "event_type": "payment.completed",
        "payload": {
            "payment_id": "pay-123",
            "status": "completed",
            "amount": {"value": 199, "currency": "ZAR"},
        },
        "received_at": NOW,
    }
    values.update(overrides)
    return PaymentProviderEvent(**values)


def test_record_authenticated_event_persists_identity(setup):
    _, _, repository = setup

    result = repository.record_authenticated_event(make_event())

    assert result["provider"] == "provider-a"
    assert result["event_id"] == "evt-123"
    assert result["event_type"] == "payment.completed"
    assert result["status"] == "received"
    assert result["is_new"] is True
    assert len(result["payload_sha256"]) == 64

    stored = repository.get_event(
        provider="provider-a",
        event_id="evt-123",
    )
    assert stored is not None
    assert stored["payload_sha256"] == result["payload_sha256"]


def test_identical_delivery_is_recognised_as_duplicate(setup):
    _, _, repository = setup

    original = repository.record_authenticated_event(make_event())
    duplicate = repository.record_authenticated_event(
        make_event(received_at=NOW + timedelta(minutes=5))
    )

    assert original["is_new"] is True
    assert duplicate["is_new"] is False
    assert duplicate["provider"] == original["provider"]
    assert duplicate["event_id"] == original["event_id"]
    assert duplicate["payload_sha256"] == original["payload_sha256"]
    assert duplicate["received_at"] == original["received_at"]


def test_duplicate_delivery_does_not_reset_processing_state(setup):
    _, database, repository = setup

    repository.record_authenticated_event(make_event())

    with database.transaction() as connection:
        connection.execute(
            """UPDATE payment_provider_events
               SET status = 'processed', processed_at = ?
               WHERE provider = ? AND event_id = ?""",
            (
                "2026-11-15T10:10:00+00:00",
                "provider-a",
                "evt-123",
            ),
        )

    duplicate = repository.record_authenticated_event(make_event())

    assert duplicate["is_new"] is False
    assert duplicate["status"] == "processed"
    assert duplicate["processed_at"] == "2026-11-15T10:10:00+00:00"


@pytest.mark.parametrize(
    "overrides",
    [
        {"event_type": "payment.failed"},
        {
            "payload": {
                "payment_id": "different-payment",
                "status": "completed",
            }
        },
    ],
)
def test_reused_event_id_with_different_data_is_rejected(setup, overrides):
    _, _, repository = setup

    repository.record_authenticated_event(make_event())

    with pytest.raises(ValueError, match="reused with different event data"):
        repository.record_authenticated_event(make_event(**overrides))


def test_same_event_id_is_allowed_for_different_providers(setup):
    _, _, repository = setup

    first = repository.record_authenticated_event(
        make_event(provider="provider-a")
    )
    second = repository.record_authenticated_event(
        make_event(provider="provider-b")
    )

    assert first["is_new"] is True
    assert second["is_new"] is True

    assert repository.get_event(
        provider="provider-a",
        event_id="evt-123",
    ) is not None

    assert repository.get_event(
        provider="provider-b",
        event_id="evt-123",
    ) is not None


def test_event_survives_database_reinitialisation(setup):
    database_path, _, repository = setup

    original = repository.record_authenticated_event(make_event())

    reopened_database = SQLiteDatabase(database_path)
    reopened_database.initialize()
    reopened_repository = SQLitePaymentProviderEventRepository(
        reopened_database
    )

    stored = reopened_repository.get_event(
        provider="provider-a",
        event_id="evt-123",
    )

    assert stored is not None
    assert stored["event_id"] == original["event_id"]
    assert stored["payload_sha256"] == original["payload_sha256"]

    duplicate = reopened_repository.record_authenticated_event(make_event())
    assert duplicate["is_new"] is False


def test_raw_payload_is_not_persisted(setup):
    _, database, repository = setup

    repository.record_authenticated_event(make_event())

    with database.connection() as connection:
        columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(payment_provider_events)"
            ).fetchall()
        }

        row = connection.execute(
            """SELECT * FROM payment_provider_events
               WHERE provider = ? AND event_id = ?""",
            ("provider-a", "evt-123"),
        ).fetchone()

    assert "payload" not in columns
    assert "raw_payload" not in columns
    assert "payload_sha256" in columns
    assert "payment_id" not in dict(row)
    assert "pay-123" not in str(dict(row))


@pytest.mark.parametrize(
    "payload",
    [
        {"value": {"unsupported"}},
        {"value": object()},
        {"value": float("nan")},
        {"value": float("inf")},
    ],
)
def test_non_json_safe_payload_is_rejected_before_insert(setup, payload):
    _, _, repository = setup

    event = make_event(payload=payload)

    with pytest.raises(ValueError, match="JSON-safe"):
        repository.record_authenticated_event(event)

    assert repository.get_event(
        provider="provider-a",
        event_id="evt-123",
    ) is None


def test_payload_over_256_kib_is_rejected(setup):
    _, _, repository = setup

    event = make_event(payload={"data": "x" * (262145)})

    with pytest.raises(ValueError, match="256 KiB"):
        repository.record_authenticated_event(event)

    assert repository.get_event(
        provider="provider-a",
        event_id="evt-123",
    ) is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"provider": "p" * 129},
        {"event_id": "e" * 257},
        {"event_type": "t" * 257},
    ],
)
def test_identity_fields_have_storage_length_limits(setup, overrides):
    _, _, repository = setup

    with pytest.raises(ValueError):
        repository.record_authenticated_event(make_event(**overrides))


@pytest.mark.parametrize(
    "provider,event_id",
    [
        ("", "evt-123"),
        ("provider-a", ""),
        ("   ", "evt-123"),
        ("provider-a", "   "),
    ],
)
def test_get_event_rejects_invalid_identity(provider, event_id, setup):
    _, _, repository = setup

    with pytest.raises(ValueError):
        repository.get_event(provider=provider, event_id=event_id)


def test_repository_rejects_non_event_input(setup):
    _, _, repository = setup

    with pytest.raises(TypeError, match="PaymentProviderEvent"):
        repository.record_authenticated_event({"event_id": "evt-123"})


def test_repository_rejects_non_database_dependency():
    with pytest.raises(TypeError, match="SQLiteDatabase"):
        SQLitePaymentProviderEventRepository(object())



def _claim(repository, claimed_at=NOW):
    result = repository.claim_event(
        provider="provider-a",
        event_id="evt-123",
        claimed_at=claimed_at,
    )
    assert result is not None
    return result["claim_token"]


def test_claim_creates_hashed_lease(setup):
    _, _, repository = setup
    repository.record_authenticated_event(make_event())
    result = repository.claim_event(
        provider="provider-a", event_id="evt-123", claimed_at=NOW
    )
    assert result is not None
    assert result["attempt_count"] == 1
    assert len(result["lease_token_hash"]) == 64
    assert result["claim_token"] != result["lease_token_hash"]
    assert result["claim_token"] not in str(
        repository.get_event(provider="provider-a", event_id="evt-123")
    )


def test_active_lease_blocks_second_worker(setup):
    _, _, repository = setup
    repository.record_authenticated_event(make_event())
    first = repository.claim_event(
        provider="provider-a", event_id="evt-123", claimed_at=NOW
    )
    second = repository.claim_event(
        provider="provider-a",
        event_id="evt-123",
        claimed_at=NOW + timedelta(seconds=30),
    )
    assert first is not None
    assert second is None
    assert repository.get_event(
        provider="provider-a", event_id="evt-123"
    )["attempt_count"] == 1


def test_expired_lease_can_be_reclaimed(setup):
    _, _, repository = setup
    repository.record_authenticated_event(make_event())
    old_token = _claim(repository)
    new_claim = repository.claim_event(
        provider="provider-a",
        event_id="evt-123",
        claimed_at=NOW + timedelta(minutes=2),
    )
    assert new_claim is not None
    assert new_claim["claim_token"] != old_token
    assert new_claim["attempt_count"] == 2

    with pytest.raises(ValueError, match="valid, unexpired event lease"):
        repository.mark_processed(
            provider="provider-a",
            event_id="evt-123",
            processed_at=NOW + timedelta(minutes=2, seconds=1),
            claim_token=old_token,
        )

    result = repository.mark_processed(
        provider="provider-a",
        event_id="evt-123",
        processed_at=NOW + timedelta(minutes=2, seconds=1),
        claim_token=new_claim["claim_token"],
    )
    assert result["status"] == "processed"
    assert result["lease_token_hash"] is None
    assert result["lease_expires_at"] is None


def test_mark_processed_requires_valid_claim(setup):
    _, _, repository = setup
    repository.record_authenticated_event(make_event())
    with pytest.raises(ValueError, match="valid, unexpired event lease"):
        repository.mark_processed(
            provider="provider-a",
            event_id="evt-123",
            processed_at=NOW,
            claim_token="invalid-token",
        )


def test_mark_processed_transitions_received_event(setup):
    _, _, repository = setup
    repository.record_authenticated_event(make_event())
    token = _claim(repository)
    result = repository.mark_processed(
        provider="provider-a",
        event_id="evt-123",
        processed_at=NOW + timedelta(minutes=1),
        claim_token=token,
    )
    assert result["status"] == "processed"
    assert result["processed_at"] is not None
    assert result["failure_reason"] is None


def test_mark_processed_is_idempotent(setup):
    _, _, repository = setup
    repository.record_authenticated_event(make_event())
    token = _claim(repository)
    first = repository.mark_processed(
        provider="provider-a",
        event_id="evt-123",
        processed_at=NOW,
        claim_token=token,
    )
    repeated = repository.mark_processed(
        provider="provider-a",
        event_id="evt-123",
        processed_at=NOW + timedelta(minutes=5),
        claim_token=token,
    )
    assert repeated["status"] == "processed"
    assert repeated["processed_at"] == first["processed_at"]


def test_mark_rejected_persists_reason(setup):
    _, _, repository = setup
    repository.record_authenticated_event(make_event())
    token = _claim(repository)
    result = repository.mark_rejected(
        provider="provider-a",
        event_id="evt-123",
        reason="Semantic verification failed.",
        processed_at=NOW,
        claim_token=token,
    )
    assert result["status"] == "rejected"
    assert result["failure_reason"] == "Semantic verification failed."
    assert result["lease_token_hash"] is None


def test_mark_rejected_is_idempotent(setup):
    _, _, repository = setup
    repository.record_authenticated_event(make_event())
    token = _claim(repository)
    first = repository.mark_rejected(
        provider="provider-a",
        event_id="evt-123",
        reason="Invalid payment reference.",
        processed_at=NOW,
        claim_token=token,
    )
    repeated = repository.mark_rejected(
        provider="provider-a",
        event_id="evt-123",
        reason="Invalid payment reference.",
        processed_at=NOW + timedelta(minutes=5),
        claim_token=token,
    )
    assert repeated["processed_at"] == first["processed_at"]


def test_terminal_events_cannot_change_state(setup):
    _, _, repository = setup
    repository.record_authenticated_event(make_event())
    token = _claim(repository)
    repository.mark_rejected(
        provider="provider-a",
        event_id="evt-123",
        reason="Rejected.",
        processed_at=NOW,
        claim_token=token,
    )
    with pytest.raises(ValueError, match="different reason"):
        repository.mark_rejected(
            provider="provider-a",
            event_id="evt-123",
            reason="Changed reason.",
            processed_at=NOW,
            claim_token=token,
        )
    with pytest.raises(ValueError, match="Only received events"):
        repository.mark_processed(
            provider="provider-a",
            event_id="evt-123",
            processed_at=NOW,
            claim_token=token,
        )


def test_processed_event_cannot_be_rejected(setup):
    _, _, repository = setup
    repository.record_authenticated_event(make_event())
    token = _claim(repository)
    repository.mark_processed(
        provider="provider-a",
        event_id="evt-123",
        processed_at=NOW,
        claim_token=token,
    )
    with pytest.raises(ValueError, match="Only received events"):
        repository.mark_rejected(
            provider="provider-a",
            event_id="evt-123",
            reason="Late rejection.",
            processed_at=NOW,
            claim_token=token,
        )


def test_claim_rejects_missing_event(setup):
    _, _, repository = setup
    with pytest.raises(ValueError, match="does not exist"):
        repository.claim_event(
            provider="provider-a", event_id="missing", claimed_at=NOW
        )


def test_claim_does_not_reopen_terminal_event(setup):
    _, _, repository = setup
    repository.record_authenticated_event(make_event())
    token = _claim(repository)
    repository.mark_processed(
        provider="provider-a",
        event_id="evt-123",
        processed_at=NOW,
        claim_token=token,
    )
    assert repository.claim_event(
        provider="provider-a",
        event_id="evt-123",
        claimed_at=NOW + timedelta(minutes=5),
    ) is None


def test_claim_validates_lease_duration(setup):
    _, _, repository = setup
    repository.record_authenticated_event(make_event())
    for duration in (
        timedelta(0),
        timedelta(milliseconds=500),
        timedelta(hours=1, seconds=1),
    ):
        with pytest.raises(ValueError):
            repository.claim_event(
                provider="provider-a",
                event_id="evt-123",
                claimed_at=NOW,
                lease_duration=duration,
            )
    with pytest.raises(TypeError):
        repository.claim_event(
            provider="provider-a",
            event_id="evt-123",
            claimed_at=NOW,
            lease_duration=120,
        )


def test_concurrent_workers_cannot_claim_same_event(setup):
    from concurrent.futures import ThreadPoolExecutor

    _, _, repository = setup
    repository.record_authenticated_event(make_event())

    def attempt(_):
        return repository.claim_event(
            provider="provider-a",
            event_id="evt-123",
            claimed_at=NOW,
        )

    with ThreadPoolExecutor(max_workers=8) as executor:
        claims = list(executor.map(attempt, range(8)))

    assert sum(item is not None for item in claims) == 1
    assert repository.get_event(
        provider="provider-a", event_id="evt-123"
    )["attempt_count"] == 1
