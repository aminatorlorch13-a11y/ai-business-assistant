from __future__ import annotations

import sqlite3
from decimal import Decimal

from app.commercial.purchase_record import PurchaseRecord
from app.commercial.subscription_settlement import _add_calendar_months
from app.persistence.serialization import datetime_to_storage


def settle_payment_attempt_on_connection(
    connection: sqlite3.Connection,
    record: PurchaseRecord,
    *,
    attempt_id: str,
    provider_payment_id: str,
) -> bool:
    """Atomically record a verified purchase and settle its payment attempt."""
    if not isinstance(record, PurchaseRecord):
        raise TypeError("record must be a PurchaseRecord.")
    if not isinstance(attempt_id, str) or not attempt_id.strip() or len(attempt_id) > 128:
        raise ValueError("attempt_id must be a non-empty string of at most 128 characters.")
    if (
        not isinstance(provider_payment_id, str)
        or not provider_payment_id.strip()
        or len(provider_payment_id) > 256
    ):
        raise ValueError("provider_payment_id must be a non-empty string of at most 256 characters.")

    purchase = record.purchase
    recorded_timestamp = datetime_to_storage(record.recorded_at)
    paid_timestamp = datetime_to_storage(purchase.paid_at)

    attempt = connection.execute(
        """
        SELECT attempt_id, business_id, subscription_id, provider,
               provider_payment_id, amount, currency, status,
               expires_at
        FROM payment_attempts
        WHERE attempt_id = ?
        """,
        (attempt_id,),
    ).fetchone()

    if attempt is None:
        raise ValueError("Payment attempt does not exist.")

    if (
        attempt["business_id"] != purchase.business_id
        or attempt["provider"] != purchase.provider
        or attempt["provider_payment_id"] != provider_payment_id
        or Decimal(attempt["amount"]) != purchase.amount
        or attempt["currency"] != purchase.currency
    ):
        raise ValueError("Verified purchase does not match its persisted payment attempt.")

    if attempt["status"] == "settled":
        return False

    if attempt["status"] not in {"created", "checkout_created", "pending"}:
        raise ValueError("Payment attempt is not eligible for settlement.")

    if attempt["expires_at"] is not None:
        from datetime import datetime

        expires_at = datetime.fromisoformat(attempt["expires_at"])
        if expires_at.tzinfo is None or expires_at.utcoffset() is None:
            raise RuntimeError("Payment attempt expiry is not timezone-aware.")
        if purchase.paid_at > expires_at:
            raise ValueError("Payment occurred after the payment attempt expired.")

    subscription = connection.execute(
        """
        SELECT s.subscription_id, s.business_id, s.plan_id, s.status,
               s.current_period_start, s.current_period_end,
               s.cancel_at_period_end, p.amount, p.currency,
               p.interval_months, p.active
        FROM business_subscriptions AS s
        JOIN subscription_plans AS p ON p.plan_id = s.plan_id
        WHERE s.subscription_id = ?
        """,
        (attempt["subscription_id"],),
    ).fetchone()

    if subscription is None:
        raise ValueError("Payment attempt subscription does not exist.")
    if subscription["business_id"] != purchase.business_id:
        raise ValueError("Payment attempt subscription belongs to another business.")
    if subscription["active"] != 1:
        raise ValueError("The subscription plan is inactive.")
    if subscription["status"] not in ("pending", "active", "past_due"):
        raise ValueError("This subscription cannot be settled.")
    if subscription["cancel_at_period_end"] == 1:
        raise ValueError("A subscription scheduled for cancellation cannot renew.")
    if Decimal(subscription["amount"]) != purchase.amount:
        raise ValueError("Verified payment amount does not match the subscription plan.")
    if subscription["currency"] != purchase.currency:
        raise ValueError("Verified payment currency does not match the subscription plan.")

    try:
        connection.execute(
            """
            INSERT INTO purchase_records(
                provider, provider_event_id, business_id,
                amount, currency, paid_at, recorded_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                purchase.provider,
                purchase.provider_event_id,
                purchase.business_id,
                str(purchase.amount),
                purchase.currency,
                paid_timestamp,
                recorded_timestamp,
            ),
        )
    except sqlite3.IntegrityError as exc:
        existing = connection.execute(
            """
            SELECT business_id, amount, currency
            FROM purchase_records
            WHERE provider = ? AND provider_event_id = ?
            """,
            (purchase.provider, purchase.provider_event_id),
        ).fetchone()
        if existing is not None:
            if (
                existing["business_id"] != purchase.business_id
                or Decimal(existing["amount"]) != purchase.amount
                or existing["currency"] != purchase.currency
            ):
                raise ValueError("Provider event identity conflicts with an existing purchase.") from exc
            return False
        raise ValueError("Verified purchase could not be recorded.") from exc

    previous_period = None
    first_period = None

    if subscription["current_period_end"] is not None:
        previous_period = connection.execute(
            """
            SELECT period_end
            FROM subscription_billing_periods
            WHERE subscription_id = ?
            ORDER BY period_end DESC
            LIMIT 1
            """,
            (attempt["subscription_id"],),
        ).fetchone()
        first_period = connection.execute(
            """
            SELECT period_start
            FROM subscription_billing_periods
            WHERE subscription_id = ?
            ORDER BY period_start ASC
            LIMIT 1
            """,
            (attempt["subscription_id"],),
        ).fetchone()

    if previous_period is None or first_period is None:
        period_start = purchase.paid_at
        anchor_day = period_start.day
    else:
        from datetime import datetime

        previous_end = datetime.fromisoformat(previous_period["period_end"])
        original_start = datetime.fromisoformat(first_period["period_start"])
        period_start = max(purchase.paid_at, previous_end)
        anchor_day = original_start.day

    period_end = _add_calendar_months(
        period_start,
        subscription["interval_months"],
        anchor_day,
    )

    connection.execute(
        """
        INSERT INTO subscription_billing_periods(
            billing_period_id, subscription_id, business_id,
            provider, provider_event_id, period_start, period_end,
            amount, currency, paid_at, recorded_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            __import__("uuid").uuid4().hex,
            attempt["subscription_id"],
            purchase.business_id,
            purchase.provider,
            purchase.provider_event_id,
            datetime_to_storage(period_start),
            datetime_to_storage(period_end),
            str(purchase.amount),
            purchase.currency,
            paid_timestamp,
            recorded_timestamp,
        ),
    )

    connection.execute(
        """
        UPDATE business_subscriptions
        SET status = 'active',
            current_period_start = ?,
            current_period_end = ?,
            updated_at = ?
        WHERE subscription_id = ?
        """,
        (
            datetime_to_storage(period_start),
            datetime_to_storage(period_end),
            recorded_timestamp,
            attempt["subscription_id"],
        ),
    )

    connection.execute(
        """
        INSERT INTO commercial_states(business_id, status)
        VALUES (?, 'active')
        ON CONFLICT(business_id)
        DO UPDATE SET status = 'active'
        """,
        (purchase.business_id,),
    )

    inserted = connection.execute(
        "INSERT OR IGNORE INTO paid_business_ledger(business_id) VALUES (?)",
        (purchase.business_id,),
    ).rowcount

    if inserted == 1:
        connection.execute(
            """
            UPDATE launch_program
            SET paid_businesses = MIN(target_businesses, paid_businesses + 1)
            WHERE singleton_id = 1
            """
        )

    updated = connection.execute(
        """
        UPDATE payment_attempts
        SET status = 'settled', failure_reason = NULL, updated_at = ?
        WHERE attempt_id = ?
          AND business_id = ?
          AND provider = ?
          AND provider_payment_id = ?
          AND status IN ('created', 'checkout_created', 'pending')
        """,
        (
            recorded_timestamp,
            attempt_id,
            purchase.business_id,
            purchase.provider,
            provider_payment_id,
        ),
    ).rowcount

    if updated != 1:
        raise RuntimeError("Payment attempt could not be atomically settled.")

    return True
