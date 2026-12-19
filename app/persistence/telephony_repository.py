from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
from uuid import uuid4

from app.persistence.database import SQLiteDatabase


CALL_STATUSES = {
    "created", "initiated", "ringing", "answered",
    "completed", "failed", "cancelled", "unknown",
}
NUMBER_STATUSES = {"provisioning", "active", "suspended", "released"}
CALL_PURPOSES = {"attention_escalation", "owner_callback", "owner_initiated"}
CALL_DIRECTIONS = {"inbound", "outbound"}

CALL_STATUS_TRANSITIONS = {
    "created": {"initiated", "failed", "cancelled"},
    "initiated": {"ringing", "answered", "completed", "failed", "cancelled", "unknown"},
    "ringing": {"answered", "completed", "failed", "cancelled", "unknown"},
    "answered": {"completed", "failed", "unknown"},
    "completed": set(),
    "failed": set(),
    "cancelled": set(),
    "unknown": set(),
}
RECEIPT_STATES = {"received", "processed", "rejected"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _required(value: str, field: str, maximum: int = 256) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError(f"{field} must be a non-empty string of at most {maximum} characters.")
    return value.strip()


def _phone(value: str, field: str) -> str:
    value = _required(value, field, 32)
    if not re.fullmatch(r"\+[1-9][0-9]{7,14}", value):
        raise ValueError(f"{field} must be an E.164 phone number.")
    return value


class SQLiteTelephonyRepository:
    """Durable persistence for one shared caller ID and tenant-bound calls."""

    def __init__(self, database: SQLiteDatabase) -> None:
        self.database = database

    def get_shared_number(self) -> dict[str, object] | None:
        with self.database.connection() as db:
            row = db.execute(
                """
                SELECT number_key, provider, provider_number_id,
                       phone_number_e164, status, created_at, updated_at
                FROM amination_shared_telephony_numbers
                WHERE number_key = 1
                """
            ).fetchone()
        return dict(row) if row else None

    def register_shared_number(
        self, *, provider: str, provider_number_id: str,
        phone_number_e164: str, status: str = "provisioning",
    ) -> None:
        provider = _required(provider, "provider", 64).casefold()
        provider_number_id = _required(provider_number_id, "provider_number_id", 256)
        phone_number_e164 = _phone(phone_number_e164, "phone_number_e164")
        if status not in NUMBER_STATUSES:
            raise ValueError("Unsupported shared number status.")
        now = _now()
        with self.database.transaction() as db:
            existing = db.execute(
                "SELECT number_key FROM amination_shared_telephony_numbers WHERE number_key = 1"
            ).fetchone()
            if existing:
                raise RuntimeError("A shared Amination calling number is already registered.")
            db.execute(
                """
                INSERT INTO amination_shared_telephony_numbers
                    (number_key, provider, provider_number_id, phone_number_e164,
                     status, created_at, updated_at)
                VALUES (1, ?, ?, ?, ?, ?, ?)
                """,
                (provider, provider_number_id, phone_number_e164, status, now, now),
            )

    def set_shared_number_status(self, *, status: str) -> bool:
        if status not in NUMBER_STATUSES:
            raise ValueError("Unsupported shared number status.")
        with self.database.transaction() as db:
            result = db.execute(
                """
                UPDATE amination_shared_telephony_numbers
                SET status = ?, updated_at = ?
                WHERE number_key = 1
                """,
                (status, _now()),
            )
        return result.rowcount == 1

    def create_call_session(
        self, *, business_id: str, user_id: str, provider: str,
        direction: str, purpose: str, idempotency_key: str,
        source_number_e164: str, destination_number_e164: str,
        attempt_number: int = 1, attention_event_id: str | None = None,
        call_session_id: str | None = None, dispatch_due_at: str | None = None,
    ) -> str:
        business_id = _required(business_id, "business_id")
        user_id = _required(user_id, "user_id")
        provider = _required(provider, "provider", 64).casefold()
        idempotency_key = _required(idempotency_key, "idempotency_key", 256)
        source_number_e164 = _phone(source_number_e164, "source_number_e164")
        destination_number_e164 = _phone(destination_number_e164, "destination_number_e164")
        if direction not in CALL_DIRECTIONS:
            raise ValueError("Unsupported call direction.")
        if purpose not in CALL_PURPOSES:
            raise ValueError("Unsupported call purpose.")
        if isinstance(attempt_number, bool) or not isinstance(attempt_number, int) or not 1 <= attempt_number <= 3:
            raise ValueError("attempt_number must be between 1 and 3.")
        if attention_event_id is not None:
            attention_event_id = _required(attention_event_id, "attention_event_id")
        call_session_id = call_session_id or str(uuid4())
        call_session_id = _required(call_session_id, "call_session_id")
        now = _now()

        with self.database.transaction() as db:
            number = db.execute(
                """
                SELECT provider, phone_number_e164, status
                FROM amination_shared_telephony_numbers
                WHERE number_key = 1
                """
            ).fetchone()
            if not number or number["status"] != "active":
                raise RuntimeError("The shared Amination calling number is not active.")
            if number["provider"] != provider or number["phone_number_e164"] != source_number_e164:
                raise PermissionError("Call source does not match the active shared number.")
            db.execute(
                """
                INSERT INTO telephony_call_sessions (
                    call_session_id, shared_number_key, business_id, user_id,
                    attention_event_id, provider, direction, purpose,
                    idempotency_key, attempt_number, source_number_e164,
                    destination_number_e164, status, dispatch_due_at, created_at, updated_at
                ) VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'created', ?, ?, ?)
                """,
                (
                    call_session_id, business_id, user_id, attention_event_id,
                    provider, direction, purpose, idempotency_key, attempt_number,
                    source_number_e164, destination_number_e164, dispatch_due_at or now, now, now,
                ),
            )
        return call_session_id

    def get_call_session(
        self, *, call_session_id: str, business_id: str, user_id: str,
    ) -> dict[str, object] | None:
        with self.database.connection() as db:
            row = db.execute(
                """
                SELECT * FROM telephony_call_sessions
                WHERE call_session_id = ? AND business_id = ? AND user_id = ?
                """,
                (call_session_id, business_id, user_id),
            ).fetchone()
        return dict(row) if row else None

    def get_call_session_for_webhook(
        self, *, call_session_id: str, provider: str,
    ) -> dict[str, object] | None:
        with self.database.connection() as db:
            row = db.execute(
                "SELECT * FROM telephony_call_sessions WHERE call_session_id = ? AND provider = ?",
                (_required(call_session_id, "call_session_id"), _required(provider, "provider", 64).casefold()),
            ).fetchone()
        return dict(row) if row else None

    def attach_provider_call_from_webhook(
        self, *, call_session_id: str, provider_call_id: str,
    ) -> bool:
        call_session_id = _required(call_session_id, "call_session_id")
        provider_call_id = _required(provider_call_id, "provider_call_id", 256)
        now = _now()
        with self.database.transaction() as db:
            row = db.execute(
                """SELECT provider_call_id, dispatch_started_at, status
                   FROM telephony_call_sessions
                   WHERE call_session_id = ? AND provider = 'telnyx'""",
                (call_session_id,),
            ).fetchone()
            if row is None or row["dispatch_started_at"] is None:
                return False
            if row["provider_call_id"] not in (None, provider_call_id):
                return False
            if row["status"] in {"completed", "failed", "cancelled", "unknown"}:
                return False
            db.execute(
                """UPDATE telephony_call_sessions
                   SET provider_call_id = ?,
                       status = CASE WHEN status = 'created' THEN 'initiated' ELSE status END,
                       started_at = COALESCE(started_at, ?), updated_at = ?
                   WHERE call_session_id = ? AND provider = 'telnyx'
                     AND (provider_call_id IS NULL OR provider_call_id = ?)""",
                (provider_call_id, now, now, call_session_id, provider_call_id),
            )
            return True

    def get_call_by_provider_id(
        self, *, provider: str, provider_call_id: str,
    ) -> dict[str, object] | None:
        with self.database.connection() as db:
            row = db.execute(
                """
                SELECT * FROM telephony_call_sessions
                WHERE provider = ? AND provider_call_id = ?
                """,
                (provider, provider_call_id),
            ).fetchone()
        return dict(row) if row else None

    def attach_provider_call(
        self, *, call_session_id: str, provider_call_id: str,
        status: str = "initiated", claim_token: str | None = None,
    ) -> bool:
        provider_call_id = _required(provider_call_id, "provider_call_id", 256)
        if status not in CALL_STATUSES - {"created", "ringing", "answered", "completed", "cancelled", "unknown"}:
            raise ValueError("Provider call must begin in initiated or failed state.")
        now = _now()
        if claim_token is None:
            condition = "dispatch_claim_token IS NULL AND dispatch_started_at IS NULL"
            params = (provider_call_id, status, status, now, now, call_session_id)
        else:
            claim_token = _required(claim_token, "claim_token", 128)
            condition = (
                "dispatch_claim_token = ? AND dispatch_started_at IS NOT NULL "
                "AND dispatch_lease_until > ?"
            )
            params = (
                provider_call_id, status, status, now, now,
                call_session_id, claim_token, now,
            )
        with self.database.transaction() as db:
            result = db.execute(
                f"""
                UPDATE telephony_call_sessions
                SET provider_call_id = ?, status = ?, provider_status = ?,
                    started_at = ?, updated_at = ?,
                    dispatch_claim_token = NULL, dispatch_worker_id = NULL,
                    dispatch_claimed_at = NULL, dispatch_lease_until = NULL
                WHERE call_session_id = ? AND status = 'created'
                  AND provider_call_id IS NULL AND {condition}
                """,
                params,
            )
        return result.rowcount == 1

    def claim_next_call_for_dispatch(
        self, *, worker_id: str, lease_seconds: int = 90,
    ) -> dict[str, object] | None:
        worker_id = _required(worker_id, "worker_id", 128)
        if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int) or not 10 <= lease_seconds <= 900:
            raise ValueError("lease_seconds must be between 10 and 900.")
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        lease_until = (now_dt + timedelta(seconds=lease_seconds)).isoformat()
        token = str(uuid4())
        with self.database.transaction() as db:
            row = db.execute(
                """
                UPDATE telephony_call_sessions
                SET dispatch_claim_token = ?, dispatch_worker_id = ?,
                    dispatch_claimed_at = ?, dispatch_lease_until = ?, updated_at = ?
                WHERE call_session_id = (
                    SELECT call_session_id FROM telephony_call_sessions
                    WHERE direction = 'outbound' AND status = 'created'
                      AND dispatch_started_at IS NULL
                      AND (dispatch_due_at IS NULL OR dispatch_due_at <= ?)
                      AND (dispatch_claim_token IS NULL OR dispatch_lease_until <= ?)
                    ORDER BY COALESCE(dispatch_due_at, created_at), created_at
                    LIMIT 1
                )
                  AND status = 'created' AND dispatch_started_at IS NULL
                  AND (dispatch_claim_token IS NULL OR dispatch_lease_until <= ?)
                RETURNING *
                """,
                (token, worker_id, now, lease_until, now, now, now, now),
            ).fetchone()
        return dict(row) if row else None

    def mark_call_dispatch_started(
        self, *, call_session_id: str, claim_token: str,
    ) -> bool:
        call_session_id = _required(call_session_id, "call_session_id")
        claim_token = _required(claim_token, "claim_token", 128)
        now = _now()
        with self.database.transaction() as db:
            result = db.execute(
                """
                UPDATE telephony_call_sessions
                SET dispatch_started_at = ?, updated_at = ?
                WHERE call_session_id = ? AND status = 'created'
                  AND provider_call_id IS NULL AND dispatch_started_at IS NULL
                  AND dispatch_claim_token = ? AND dispatch_lease_until > ?
                """,
                (now, now, call_session_id, claim_token, now),
            )
        return result.rowcount == 1

    def recover_expired_call_dispatches(self) -> dict[str, int]:
        now = _now()
        with self.database.transaction() as db:
            uncertain = db.execute(
                """
                UPDATE telephony_call_sessions
                SET status = 'unknown', provider_status = 'dispatch_outcome_unknown',
                    failure_reason = 'Dispatch lease expired after provider request may have started.',
                    ended_at = ?, updated_at = ?,
                    dispatch_claim_token = NULL, dispatch_worker_id = NULL,
                    dispatch_claimed_at = NULL, dispatch_lease_until = NULL
                WHERE direction = 'outbound' AND status = 'created'
                  AND dispatch_started_at IS NOT NULL
                  AND dispatch_lease_until <= ?
                """,
                (now, now, now),
            )
            released = db.execute(
                """
                UPDATE telephony_call_sessions
                SET dispatch_claim_token = NULL, dispatch_worker_id = NULL,
                    dispatch_claimed_at = NULL, dispatch_lease_until = NULL,
                    updated_at = ?
                WHERE direction = 'outbound' AND status = 'created'
                  AND dispatch_started_at IS NULL
                  AND dispatch_claim_token IS NOT NULL
                  AND dispatch_lease_until <= ?
                """,
                (now, now),
            )
        return {
            "marked_unknown": uncertain.rowcount,
            "released_unstarted": released.rowcount,
        }

    def update_call_status(
        self, *, provider: str, provider_call_id: str,
        status: str, provider_status: str | None = None,
        failure_reason: str | None = None,
    ) -> bool:
        if status not in CALL_STATUSES:
            raise ValueError("Unsupported call status.")
        now = _now()
        with self.database.transaction() as db:
            row = db.execute(
                """
                SELECT status FROM telephony_call_sessions
                WHERE provider = ? AND provider_call_id = ?
                """,
                (provider, provider_call_id),
            ).fetchone()
            if row is None:
                return False
            current = row["status"]
            if status == current:
                return True
            if status not in CALL_STATUS_TRANSITIONS.get(current, set()):
                return False
            terminal = {"completed", "failed", "cancelled", "unknown"}
            answered_at = now if status == "answered" else None
            ended_at = now if status in terminal else None
            result = db.execute(
                """
                UPDATE telephony_call_sessions
                SET status = ?, provider_status = ?,
                    answered_at = COALESCE(answered_at, ?),
                    ended_at = COALESCE(ended_at, ?),
                    failure_reason = COALESCE(?, failure_reason),
                    updated_at = ?
                WHERE provider = ? AND provider_call_id = ?
                """,
                (
                    status, provider_status, answered_at, ended_at,
                    failure_reason, now, provider, provider_call_id,
                ),
            )
        return result.rowcount == 1

    def acknowledge_call(
        self, *, call_session_id: str, business_id: str, user_id: str,
        method: str,
    ) -> bool:
        method = _required(method, "method", 64)
        now = _now()
        with self.database.transaction() as db:
            result = db.execute(
                """
                UPDATE telephony_call_sessions
                SET acknowledged_at = COALESCE(acknowledged_at, ?),
                    acknowledgement_method = COALESCE(acknowledgement_method, ?),
                    updated_at = ?
                WHERE call_session_id = ? AND business_id = ? AND user_id = ?
                  AND status = 'answered'
                """,
                (now, method, now, call_session_id, business_id, user_id),
            )
        return result.rowcount == 1


    def append_conversation_turn(
        self, *, call_session_id: str, business_id: str, user_id: str,
        sequence_no: int, speaker: str, content: str,
        inbound_event_id: str | None = None,
    ) -> bool:
        """Append one immutable turn; duplicate sequence numbers are ignored."""
        call_session_id = _required(call_session_id, "call_session_id")
        business_id = _required(business_id, "business_id")
        user_id = _required(user_id, "user_id")
        if isinstance(sequence_no, bool) or not isinstance(sequence_no, int) or sequence_no < 1:
            raise ValueError("sequence_no must be a positive integer.")
        if speaker not in {"owner", "assistant"}:
            raise ValueError("speaker must be owner or assistant.")
        if not isinstance(content, str) or not content.strip() or len(content) > 12000:
            raise ValueError("content must contain 1 to 12000 characters.")
        with self.database.transaction() as db:
            call = db.execute(
                """
                SELECT 1 FROM telephony_call_sessions
                WHERE call_session_id = ? AND business_id = ? AND user_id = ?
                """,
                (call_session_id, business_id, user_id),
            ).fetchone()
            if call is None:
                raise PermissionError("Telephone call is not available to this tenant.")
            result = db.execute(
                """
                INSERT INTO telephony_conversation_turns (
                    turn_id, call_session_id, business_id, user_id,
                    sequence_no, speaker, content, created_at,
                    inbound_event_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT DO NOTHING
                """,
                (
                    str(uuid4()), call_session_id, business_id, user_id,
                    sequence_no, speaker, content.strip(), _now(),
                    _required(inbound_event_id, "inbound_event_id", 256)
                    if inbound_event_id is not None else None,
                ),
            )
            return result.rowcount == 1

    def get_conversation_turns(
        self, *, call_session_id: str, business_id: str, user_id: str,
    ) -> list[dict[str, object]]:
        """Read turns in order, restricted to the authenticated call owner."""
        with self.database.connection() as db:
            rows = db.execute(
                """
                SELECT sequence_no, speaker, content, created_at,
                       inbound_event_id
                FROM telephony_conversation_turns
                WHERE call_session_id = ? AND business_id = ? AND user_id = ?
                ORDER BY sequence_no ASC
                """,
                (call_session_id, business_id, user_id),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_webhook_receipt(
        self, *, provider: str, provider_event_id: str,
    ) -> dict[str, object] | None:
        provider = _required(provider, "provider", 64).casefold()
        provider_event_id = _required(provider_event_id, "provider_event_id", 256)
        with self.database.connection() as db:
            row = db.execute(
                """
                SELECT provider, provider_event_id, call_session_id,
                       event_type, payload_sha256, processing_status,
                       received_at, processed_at
                FROM telephony_webhook_receipts
                WHERE provider = ? AND provider_event_id = ?
                """,
                (provider, provider_event_id),
            ).fetchone()
        return dict(row) if row is not None else None

    def record_webhook_receipt(
        self, *, provider: str, provider_event_id: str,
        call_session_id: str, event_type: str, payload_sha256: str,
    ) -> bool:
        provider = _required(provider, "provider", 64).casefold()
        provider_event_id = _required(provider_event_id, "provider_event_id", 256)
        call_session_id = _required(call_session_id, "call_session_id")
        event_type = _required(event_type, "event_type", 128)
        if not re.fullmatch(r"[a-f0-9]{64}", payload_sha256):
            raise ValueError("payload_sha256 must be a SHA-256 hex digest.")
        with self.database.transaction() as db:
            result = db.execute(
                """
                INSERT INTO telephony_webhook_receipts (
                    receipt_id, provider, provider_event_id, call_session_id,
                    event_type, payload_sha256, processing_status, received_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'received', ?)
                ON CONFLICT(provider, provider_event_id) DO NOTHING
                """,
                (
                    str(uuid4()), provider, provider_event_id, call_session_id,
                    event_type, payload_sha256, _now(),
                ),
            )
        return result.rowcount == 1

    def finish_webhook_receipt(
        self, *, provider: str, provider_event_id: str,
        processing_status: str,
    ) -> bool:
        if processing_status not in {"processed", "rejected"}:
            raise ValueError("Webhook receipt must finish as processed or rejected.")
        now = _now()
        with self.database.transaction() as db:
            result = db.execute(
                """
                UPDATE telephony_webhook_receipts
                SET processing_status = ?, processed_at = ?
                WHERE provider = ? AND provider_event_id = ?
                  AND processing_status = 'received'
                """,
                (processing_status, now, provider, provider_event_id),
            )
        return result.rowcount == 1
