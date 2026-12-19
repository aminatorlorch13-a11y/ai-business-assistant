from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timedelta
from typing import Mapping

from app.payment.event import PaymentProviderEvent
from app.persistence.database import SQLiteDatabase
from app.persistence.serialization import datetime_to_storage


class SQLitePaymentProviderEventRepository:
    """Persist authenticated provider-event identities for replay protection.

    Call only after the provider adapter has authenticated the event.
    This repository does not authenticate events or verify payments.
    Raw payloads are not persisted.
    """

    def __init__(self, database: SQLiteDatabase) -> None:
        if not isinstance(database, SQLiteDatabase):
            raise TypeError("database must be a SQLiteDatabase.")
        self._database = database

    def record_authenticated_event(
        self, event: PaymentProviderEvent
    ) -> dict:
        if not isinstance(event, PaymentProviderEvent):
            raise TypeError("event must be a PaymentProviderEvent.")

        provider = _required(event.provider, "provider", 128)
        event_id = _required(event.event_id, "event_id", 256)
        event_type = _required(event.event_type, "event_type", 256)
        received_at = datetime_to_storage(event.received_at)
        fingerprint = _payload_fingerprint(event.payload)

        with self._database.transaction() as connection:
            existing = connection.execute(
                """SELECT * FROM payment_provider_events
                   WHERE provider = ? AND event_id = ?""",
                (provider, event_id),
            ).fetchone()

            if existing is not None:
                if (
                    existing["event_type"] != event_type
                    or existing["payload_sha256"] != fingerprint
                ):
                    raise ValueError(
                        "Provider event ID was reused with different event data."
                    )
                result = dict(existing)
                result["is_new"] = False
                return result

            connection.execute(
                """INSERT INTO payment_provider_events
                   (provider, event_id, event_type, payload_sha256,
                    received_at, status)
                   VALUES (?, ?, ?, ?, ?, 'received')""",
                (provider, event_id, event_type, fingerprint, received_at),
            )

            created = connection.execute(
                """SELECT * FROM payment_provider_events
                   WHERE provider = ? AND event_id = ?""",
                (provider, event_id),
            ).fetchone()

            result = dict(created)
            result["is_new"] = True
            return result

    def claim_event(
        self,
        *,
        provider: str,
        event_id: str,
        claimed_at: datetime,
        lease_duration: timedelta = timedelta(minutes=2),
    ) -> dict | None:
        """Atomically claim a received event for one worker.

        Returns None when another worker holds an unexpired lease or the
        event is already terminal. Expired leases can be reclaimed.
        """
        _required(provider, "provider", 128)
        _required(event_id, "event_id", 256)

        if not isinstance(lease_duration, timedelta):
            raise TypeError("lease_duration must be a timedelta.")

        seconds = lease_duration.total_seconds()
        if seconds < 1 or seconds > 3600:
            raise ValueError("lease_duration must be between 1 second and 1 hour.")

        now = datetime_to_storage(claimed_at)
        expires = datetime_to_storage(claimed_at + lease_duration)
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()

        with self._database.transaction() as connection:
            row = connection.execute(
                """SELECT * FROM payment_provider_events
                   WHERE provider = ? AND event_id = ?""",
                (provider, event_id),
            ).fetchone()

            if row is None:
                raise ValueError("Payment provider event does not exist.")

            if row["status"] != "received":
                return None

            if (
                row["lease_expires_at"] is not None
                and row["lease_expires_at"] > now
            ):
                return None

            connection.execute(
                """UPDATE payment_provider_events
                   SET lease_token_hash = ?,
                       lease_expires_at = ?,
                       attempt_count = attempt_count + 1
                   WHERE provider = ? AND event_id = ?
                     AND status = 'received'
                     AND (
                         lease_token_hash IS NULL
                         OR lease_expires_at <= ?
                     )""",
                (token_hash, expires, provider, event_id, now),
            )

            claimed = connection.execute(
                """SELECT * FROM payment_provider_events
                   WHERE provider = ? AND event_id = ?""",
                (provider, event_id),
            ).fetchone()

            if claimed is None or claimed["lease_token_hash"] != token_hash:
                return None

            result = dict(claimed)
            result["claim_token"] = token
            return result

    def mark_processed(
        self,
        *,
        provider: str,
        event_id: str,
        processed_at: datetime,
        claim_token: str,
    ) -> dict:
        """Complete an event only while holding its active worker lease."""
        _required(provider, "provider", 128)
        _required(event_id, "event_id", 256)
        timestamp = datetime_to_storage(processed_at)
        claim_token = _required(claim_token, "claim_token", 256)
        claim_hash = hashlib.sha256(claim_token.encode("utf-8")).hexdigest()

        with self._database.transaction() as connection:
            row = connection.execute(
                """SELECT * FROM payment_provider_events
                   WHERE provider = ? AND event_id = ?""",
                (provider, event_id),
            ).fetchone()

            if row is None:
                raise ValueError("Payment provider event does not exist.")

            if row["status"] == "processed":
                return dict(row)

            if row["status"] != "received":
                raise ValueError(
                    "Only received events can be marked as processed."
                )

            if (
                row["lease_token_hash"] != claim_hash
                or row["lease_expires_at"] is None
                or row["lease_expires_at"] <= timestamp
            ):
                raise ValueError("A valid, unexpired event lease is required.")

            connection.execute(
                """UPDATE payment_provider_events
                   SET status = 'processed',
                       processed_at = ?,
                       failure_reason = NULL,
                       lease_token_hash = NULL,
                       lease_expires_at = NULL
                   WHERE provider = ? AND event_id = ?
                     AND status = 'received'
                     AND lease_token_hash = ?
                     AND lease_expires_at > ?""",
                (timestamp, provider, event_id, claim_hash, timestamp),
            )

            updated = connection.execute(
                """SELECT * FROM payment_provider_events
                   WHERE provider = ? AND event_id = ?""",
                (provider, event_id),
            ).fetchone()

            return dict(updated)

    def mark_rejected(
        self,
        *,
        provider: str,
        event_id: str,
        reason: str,
        processed_at: datetime,
        claim_token: str,
    ) -> dict:
        """Reject an event only while holding its active worker lease."""
        _required(provider, "provider", 128)
        _required(event_id, "event_id", 256)
        reason = _required(reason, "reason", 1000)
        timestamp = datetime_to_storage(processed_at)
        claim_token = _required(claim_token, "claim_token", 256)
        claim_hash = hashlib.sha256(claim_token.encode("utf-8")).hexdigest()

        with self._database.transaction() as connection:
            row = connection.execute(
                """SELECT * FROM payment_provider_events
                   WHERE provider = ? AND event_id = ?""",
                (provider, event_id),
            ).fetchone()

            if row is None:
                raise ValueError("Payment provider event does not exist.")

            if row["status"] == "rejected":
                if row["failure_reason"] == reason:
                    return dict(row)
                raise ValueError(
                    "Rejected event cannot be changed to a different reason."
                )

            if row["status"] != "received":
                raise ValueError(
                    "Only received events can be marked as rejected."
                )

            if (
                row["lease_token_hash"] != claim_hash
                or row["lease_expires_at"] is None
                or row["lease_expires_at"] <= timestamp
            ):
                raise ValueError("A valid, unexpired event lease is required.")

            connection.execute(
                """UPDATE payment_provider_events
                   SET status = 'rejected',
                       processed_at = ?,
                       failure_reason = ?,
                       lease_token_hash = NULL,
                       lease_expires_at = NULL
                   WHERE provider = ? AND event_id = ?
                     AND status = 'received'
                     AND lease_token_hash = ?
                     AND lease_expires_at > ?""",
                (timestamp, reason, provider, event_id, claim_hash, timestamp),
            )

            updated = connection.execute(
                """SELECT * FROM payment_provider_events
                   WHERE provider = ? AND event_id = ?""",
                (provider, event_id),
            ).fetchone()

            return dict(updated)

    def get_event(self, *, provider: str, event_id: str) -> dict | None:
        _required(provider, "provider", 128)
        _required(event_id, "event_id", 256)

        with self._database.connection() as connection:
            row = connection.execute(
                """SELECT * FROM payment_provider_events
                   WHERE provider = ? AND event_id = ?""",
                (provider, event_id),
            ).fetchone()

        return dict(row) if row is not None else None


def _required(value: object, field: str, maximum: int) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > maximum
    ):
        raise ValueError(
            f"{field} must be a non-empty string of at most {maximum} characters."
        )
    return value


def _payload_fingerprint(payload: Mapping[str, object]) -> str:
    try:
        canonical = json.dumps(
            _json_value(payload),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        encoded = canonical.encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ValueError(
            "Provider event payload must contain JSON-safe data."
        ) from exc

    if len(encoded) > 262144:
        raise ValueError("Provider event payload exceeds the 256 KiB limit.")

    return hashlib.sha256(encoded).hexdigest()


def _json_value(value: object) -> object:
    if isinstance(value, Mapping):
        if not all(isinstance(key, str) for key in value):
            raise ValueError("Provider event payload keys must be strings.")
        return {key: _json_value(item) for key, item in value.items()}

    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]

    if value is None or isinstance(value, (str, bool, int)):
        return value

    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("Non-finite numbers are not valid event data.")
        return value

    raise ValueError("Provider event payload must contain JSON-safe data.")
