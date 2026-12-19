from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.payment.attempt_request_resolver import PaymentAttemptRequestResolver
from app.payment.event import PaymentProviderEvent
from app.payment.fact_extractor import PaymentFactExtractor
from app.payment.facts import PaymentFacts
from app.persistence.database import SQLiteDatabase
from app.persistence.payment_attempt_repository import SQLitePaymentAttemptRepository
from app.persistence.subscription_repository import SQLiteSubscriptionRepository


NOW = datetime(2026, 11, 14, 10, 0, tzinfo=timezone.utc)


class StubFactExtractor(PaymentFactExtractor):
    def __init__(self, facts):
        self.facts = facts

    def extract(self, event):
        return self.facts


@pytest.fixture
def setup(tmp_path):
    database = SQLiteDatabase(tmp_path / "resolver.sqlite3")
    database.initialize()

    with database.transaction() as connection:
        connection.execute(
            """INSERT INTO businesses(
                business_id, name, owner_name, assistant_name, assistant_voice
            ) VALUES (?, ?, ?, ?, ?)""",
            ("business-a", "Business A", "Owner", "Assistant", "male"),
        )
        connection.execute(
            "INSERT INTO commercial_states(business_id, status) VALUES (?, ?)",
            ("business-a", "trial"),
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
        provider="provider-a",
        idempotency_key="request-a",
        amount=Decimal("199.00"),
        currency="ZAR",
        now=NOW,
    )
    attempts.record_provider_payment_id(
        attempt_id="attempt-a",
        business_id="business-a",
        provider_payment_id="payment-123",
        now=NOW + timedelta(minutes=1),
    )
    return database, attempts


def make_event(provider="provider-a"):
    return PaymentProviderEvent(
        provider=provider,
        event_id="event-123",
        event_type="payment.completed",
        payload={"id": "payment-123"},
        received_at=NOW + timedelta(minutes=10),
    )


def make_facts(**overrides):
    values = {
        "business_id": "business-a",
        "amount": Decimal("199.00"),
        "currency": "ZAR",
        "payment_status": "paid",
        "paid_at": NOW + timedelta(minutes=5),
        "provider_payment_id": "payment-123",
    }
    values.update(overrides)
    return PaymentFacts(**values)


def test_resolver_builds_request_from_persisted_attempt(setup):
    _, attempts = setup
    resolver = PaymentAttemptRequestResolver(
        attempt_repository=attempts,
        fact_extractor=StubFactExtractor(make_facts()),
    )

    request = resolver.resolve(make_event())

    assert request.business_id == "business-a"
    assert request.expected_amount == Decimal("199.00")
    assert request.expected_currency == "ZAR"
    assert request.requested_at == NOW
    assert request.expected_provider_payment_id == "payment-123"


def test_provider_payment_reference_is_scoped_to_provider(setup):
    _, attempts = setup
    resolver = PaymentAttemptRequestResolver(
        attempt_repository=attempts,
        fact_extractor=StubFactExtractor(make_facts()),
    )

    assert resolver.resolve(make_event(provider="different-provider")) is None


def test_unknown_provider_payment_reference_does_not_resolve(setup):
    _, attempts = setup
    resolver = PaymentAttemptRequestResolver(
        attempt_repository=attempts,
        fact_extractor=StubFactExtractor(
            make_facts(provider_payment_id="unknown-payment")
        ),
    )

    assert resolver.resolve(make_event()) is None


def test_missing_provider_payment_reference_does_not_resolve(setup):
    _, attempts = setup
    resolver = PaymentAttemptRequestResolver(
        attempt_repository=attempts,
        fact_extractor=StubFactExtractor(
            make_facts(provider_payment_id=None)
        ),
    )

    assert resolver.resolve(make_event()) is None


def test_webhook_business_and_amount_do_not_change_resolved_expectations(setup):
    _, attempts = setup
    resolver = PaymentAttemptRequestResolver(
        attempt_repository=attempts,
        fact_extractor=StubFactExtractor(
            make_facts(
                business_id="attacker-business",
                amount=Decimal("1.00"),
                currency="USD",
            )
        ),
    )

    request = resolver.resolve(make_event())

    assert request.business_id == "business-a"
    assert request.expected_amount == Decimal("199.00")
    assert request.expected_currency == "ZAR"


def test_terminal_attempt_cannot_be_used_for_payment_verification(setup):
    _, attempts = setup
    attempts.update_status(
        attempt_id="attempt-a",
        business_id="business-a",
        status="cancelled",
        now=NOW + timedelta(minutes=2),
    )
    resolver = PaymentAttemptRequestResolver(
        attempt_repository=attempts,
        fact_extractor=StubFactExtractor(make_facts()),
    )

    assert resolver.resolve(make_event()) is None


def test_fact_extractor_must_return_payment_facts(setup):
    _, attempts = setup
    resolver = PaymentAttemptRequestResolver(
        attempt_repository=attempts,
        fact_extractor=StubFactExtractor(object()),
    )

    with pytest.raises(TypeError, match="PaymentFacts"):
        resolver.resolve(make_event())
