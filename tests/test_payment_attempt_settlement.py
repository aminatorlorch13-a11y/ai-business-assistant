from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.commercial.purchase import VerifiedPurchase
from app.commercial.purchase_application import CommercialPurchaseService
from app.persistence.commercial_transaction import SQLiteCommercialTransaction
from app.persistence.database import SQLiteDatabase
from app.persistence.payment_attempt_repository import SQLitePaymentAttemptRepository
from app.persistence.subscription_repository import SQLiteSubscriptionRepository


NOW = datetime(2026, 11, 12, 12, 0, tzinfo=timezone.utc)
PROVIDER_PAYMENT_ID = "provider-payment-123"


class TransactionFactory:
    def __init__(self, database):
        self.database = database

    def begin(self):
        return SQLiteCommercialTransaction(self.database)


@pytest.fixture
def settlement_setup(tmp_path):
    database = SQLiteDatabase(tmp_path / "payment-attempt-settlement.sqlite3")
    database.initialize()

    with database.transaction() as connection:
        connection.execute(
            """
            INSERT INTO businesses(
                business_id, name, owner_name, assistant_name, assistant_voice
            ) VALUES ('business-a', 'Business A', 'Owner', 'Assistant', 'male')
            """
        )
        connection.execute(
            """
            INSERT INTO commercial_states(business_id, status)
            VALUES ('business-a', 'trial')
            """
        )
        connection.execute(
            """
            INSERT INTO users(user_id, display_name, email)
            VALUES ('owner-a', 'Owner', 'owner@example.test')
            """
        )

    subscriptions = SQLiteSubscriptionRepository(database)
    subscriptions.create_plan(
        plan_id="monthly",
        name="Monthly",
        amount=Decimal("199.00"),
        currency="ZAR",
        interval_months=1,
        now=NOW,
    )
    subscriptions.create_subscription(
        subscription_id="sub-a",
        business_id="business-a",
        plan_id="monthly",
        now=NOW,
    )

    attempts = SQLitePaymentAttemptRepository(database)
    attempts.create_attempt(
        attempt_id="attempt-a",
        business_id="business-a",
        subscription_id="sub-a",
        provider="test-provider",
        idempotency_key="checkout-business-a-1",
        amount=Decimal("199.00"),
        currency="ZAR",
        now=NOW,
        expires_at=NOW + timedelta(days=1),
    )

    with database.transaction() as connection:
        connection.execute(
            """
            UPDATE payment_attempts
            SET provider_payment_id = ?,
                status = 'pending',
                updated_at = ?
            WHERE attempt_id = ?
            """,
            (
                PROVIDER_PAYMENT_ID,
                NOW.isoformat(),
                "attempt-a",
            ),
        )

    service = CommercialPurchaseService(TransactionFactory(database))
    return database, service


def make_purchase(event_id="event-1", *, paid_at=NOW):
    return VerifiedPurchase(
        provider="test-provider",
        provider_event_id=event_id,
        business_id="business-a",
        amount=Decimal("199.00"),
        currency="ZAR",
        paid_at=paid_at,
    )


def process(service, purchase, payment_id=PROVIDER_PAYMENT_ID):
    return service.process(
        purchase,
        recorded_at=NOW,
        payment_attempt_id="attempt-a",
        provider_payment_id=payment_id,
    )


def table_counts(database):
    with database.connection() as connection:
        return {
            table: connection.execute(
                f"SELECT COUNT(*) FROM {table}"
            ).fetchone()[0]
            for table in (
                "purchase_records",
                "subscription_billing_periods",
                "paid_business_ledger",
            )
        }


def test_verified_attempt_settlement_is_atomic(settlement_setup):
    database, service = settlement_setup

    result = process(service, make_purchase())

    assert result.processed is True
    assert result.duplicate is False

    with database.connection() as connection:
        attempt = connection.execute(
            "SELECT status FROM payment_attempts WHERE attempt_id = 'attempt-a'"
        ).fetchone()
        subscription = connection.execute(
            """
            SELECT status, current_period_start, current_period_end
            FROM business_subscriptions
            WHERE subscription_id = 'sub-a'
            """
        ).fetchone()
        commercial = connection.execute(
            "SELECT status FROM commercial_states WHERE business_id = 'business-a'"
        ).fetchone()

    assert attempt["status"] == "settled"
    assert subscription["status"] == "active"
    assert subscription["current_period_start"] == NOW.isoformat()
    assert subscription["current_period_end"] == datetime(
        2026, 12, 12, 12, 0, tzinfo=timezone.utc
    ).isoformat()
    assert commercial["status"] == "active"

    assert table_counts(database) == {
        "purchase_records": 1,
        "subscription_billing_periods": 1,
        "paid_business_ledger": 1,
    }


def test_settled_attempt_cannot_apply_a_second_purchase(settlement_setup):
    database, service = settlement_setup

    first = process(service, make_purchase("event-1"))
    second = process(service, make_purchase("event-2"))

    assert first.processed is True
    assert second.processed is False
    assert second.duplicate is True

    assert table_counts(database) == {
        "purchase_records": 1,
        "subscription_billing_periods": 1,
        "paid_business_ledger": 1,
    }


def test_wrong_provider_payment_reference_is_rejected(settlement_setup):
    database, service = settlement_setup

    with pytest.raises(ValueError, match="does not match"):
        process(service, make_purchase(), payment_id="different-payment")

    assert table_counts(database) == {
        "purchase_records": 0,
        "subscription_billing_periods": 0,
        "paid_business_ledger": 0,
    }

    with database.connection() as connection:
        attempt = connection.execute(
            "SELECT status FROM payment_attempts WHERE attempt_id = 'attempt-a'"
        ).fetchone()

    assert attempt["status"] == "pending"


def test_payment_after_attempt_expiry_is_rejected(settlement_setup):
    database, service = settlement_setup

    with database.transaction() as connection:
        connection.execute(
            """
            UPDATE payment_attempts
            SET expires_at = ?
            WHERE attempt_id = 'attempt-a'
            """,
            ((NOW - timedelta(seconds=1)).isoformat(),),
        )

    with pytest.raises(ValueError, match="expired"):
        process(service, make_purchase())

    assert table_counts(database) == {
        "purchase_records": 0,
        "subscription_billing_periods": 0,
        "paid_business_ledger": 0,
    }


def test_failure_after_purchase_insert_rolls_back_everything(
    settlement_setup,
    monkeypatch,
):
    import app.commercial.payment_attempt_settlement as settlement

    database, service = settlement_setup

    def fail_period_calculation(*args, **kwargs):
        raise RuntimeError("Injected billing-period failure.")

    monkeypatch.setattr(
        settlement,
        "_add_calendar_months",
        fail_period_calculation,
    )

    with pytest.raises(RuntimeError, match="Injected billing-period failure"):
        process(service, make_purchase())

    assert table_counts(database) == {
        "purchase_records": 0,
        "subscription_billing_periods": 0,
        "paid_business_ledger": 0,
    }

    with database.connection() as connection:
        attempt = connection.execute(
            "SELECT status FROM payment_attempts WHERE attempt_id = 'attempt-a'"
        ).fetchone()
        subscription = connection.execute(
            "SELECT status FROM business_subscriptions WHERE subscription_id = 'sub-a'"
        ).fetchone()

    assert attempt["status"] == "pending"
    assert subscription["status"] == "pending"
