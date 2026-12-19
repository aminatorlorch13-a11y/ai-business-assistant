from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.commercial.purchase import VerifiedPurchase
from app.commercial.purchase_application import PurchaseApplicationResult
from app.payment.event import PaymentProviderEvent
from app.payment.event_processor import (
    PaymentEventProcessingStatus,
    PaymentEventProcessor,
)
from app.payment.request import PaymentVerificationRequest
from app.payment.verification import (
    PaymentVerificationResult,
    PaymentVerificationStatus,
)
from app.payment.verifier import PaymentVerifier


NOW = datetime(2026, 11, 17, 10, 0, tzinfo=timezone.utc)
_UNSET = object()


def make_event():
    return PaymentProviderEvent(
        provider="test_provider",
        event_id="evt_123",
        event_type="payment.completed",
        payload={"payment_id": "payment_123", "status": "paid"},
        received_at=NOW + timedelta(minutes=1),
    )


def make_request():
    return PaymentVerificationRequest(
        business_id="business_123",
        expected_amount=Decimal("499.99"),
        expected_currency="ZAR",
        requested_at=NOW,
    )


def make_purchase(**overrides):
    values = {
        "provider": "test_provider",
        "provider_event_id": "evt_123",
        "business_id": "business_123",
        "amount": Decimal("499.99"),
        "currency": "ZAR",
        "paid_at": NOW + timedelta(seconds=30),
    }
    values.update(overrides)
    return VerifiedPurchase(**values)


class FakeEventRepository:
    def __init__(self, *, status="received", busy=False):
        self.status = status
        self.busy = busy
        self.failure_reason = None
        self.claim_token = "test-claim-token"
        self.calls = []
        self.recorded_event = None

    def record_authenticated_event(self, event):
        self.calls.append("record")
        self.recorded_event = event
        return {"status": self.status, "is_new": True}

    def claim_event(
        self,
        *,
        provider,
        event_id,
        claimed_at,
        lease_duration,
    ):
        self.calls.append("claim")
        if self.busy or self.status != "received":
            return None
        return {"claim_token": self.claim_token}

    def get_event(self, *, provider, event_id):
        self.calls.append("get")
        return {
            "status": self.status,
            "failure_reason": self.failure_reason,
        }

    def mark_processed(
        self,
        *,
        provider,
        event_id,
        processed_at,
        claim_token,
    ):
        self.calls.append("processed")
        assert claim_token == self.claim_token
        self.status = "processed"
        return {"status": self.status}

    def mark_rejected(
        self,
        *,
        provider,
        event_id,
        reason,
        processed_at,
        claim_token,
    ):
        self.calls.append("rejected")
        assert claim_token == self.claim_token
        self.status = "rejected"
        self.failure_reason = reason
        return {"status": self.status}


class StubRequestResolver:
    def __init__(self, request=_UNSET, error=None):
        self.request = make_request() if request is _UNSET else request
        self.error = error
        self.calls = []

    def resolve(self, event):
        self.calls.append(event)
        if self.error is not None:
            raise self.error
        return self.request


class StubVerifier(PaymentVerifier):
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def verify(self, event, request):
        self.calls.append((event, request))
        if self.error is not None:
            raise self.error
        return self.result


class StubPurchaseService:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def process(self, purchase, recorded_at):
        self.calls.append((purchase, recorded_at))
        if self.error is not None:
            raise self.error
        return self.result


class Clock:
    def __init__(self):
        self.value = NOW + timedelta(minutes=2)

    def __call__(self):
        return self.value


def make_purchase_result(purchase, *, duplicate=False):
    return PurchaseApplicationResult(
        business_id=purchase.business_id,
        provider=purchase.provider,
        provider_event_id=purchase.provider_event_id,
        processed=not duplicate,
        duplicate=duplicate,
    )


def make_processor(
    *,
    repository=None,
    request_resolver=None,
    verifier=None,
    purchase_service=None,
    clock=None,
):
    repository = repository or FakeEventRepository()
    request_resolver = request_resolver or StubRequestResolver()

    verifier = verifier or StubVerifier(
        PaymentVerificationResult(
            status=PaymentVerificationStatus.VERIFIED,
            purchase=make_purchase(),
        )
    )

    purchase_service = purchase_service or StubPurchaseService(
        make_purchase_result(make_purchase())
    )

    processor = PaymentEventProcessor(
        event_repository=repository,
        request_resolver=request_resolver,
        verifier=verifier,
        purchase_service=purchase_service,
        clock=clock or Clock(),
    )

    return (
        processor,
        repository,
        request_resolver,
        verifier,
        purchase_service,
    )


def process(processor):
    return processor.process_authenticated_delivery(make_event())


def test_verified_delivery_applies_purchase_then_marks_event_processed():
    processor, repository, resolver, verifier, purchase_service = make_processor()

    result = process(processor)

    assert result.status is PaymentEventProcessingStatus.PROCESSED
    assert result.purchase_result.processed is True
    assert repository.status == "processed"
    assert repository.calls == ["record", "claim", "processed"]
    assert resolver.calls == [repository.recorded_event]
    assert len(verifier.calls) == 1
    assert len(purchase_service.calls) == 1


def test_verifier_receives_request_resolved_from_event():
    request = make_request()
    resolver = StubRequestResolver(request)
    processor, _, _, verifier, _ = make_processor(
        request_resolver=resolver,
    )

    process(processor)

    assert verifier.calls[0][1] is request


def test_caller_cannot_supply_verification_request():
    processor, _, _, _, _ = make_processor()

    with pytest.raises(TypeError):
        processor.process_authenticated_delivery(make_event(), make_request())


def test_commercial_purchase_is_applied_before_event_is_marked_processed():
    repository = FakeEventRepository()
    purchase = make_purchase()
    purchase_service = StubPurchaseService(make_purchase_result(purchase))
    processor, _, _, _, _ = make_processor(
        repository=repository,
        purchase_service=purchase_service,
    )

    original_mark_processed = repository.mark_processed

    def check_purchase_was_applied(**kwargs):
        assert len(purchase_service.calls) == 1
        return original_mark_processed(**kwargs)

    repository.mark_processed = check_purchase_was_applied

    result = process(processor)

    assert result.status is PaymentEventProcessingStatus.PROCESSED


def test_missing_matching_payment_attempt_rejects_event():
    repository = FakeEventRepository()
    resolver = StubRequestResolver(request=None)
    processor, _, _, verifier, purchase_service = make_processor(
        repository=repository,
        request_resolver=resolver,
    )

    result = process(processor)

    assert result.status is PaymentEventProcessingStatus.REJECTED
    assert "no active payment attempt" in result.reason
    assert repository.status == "rejected"
    assert repository.failure_reason == result.reason
    assert verifier.calls == []
    assert purchase_service.calls == []


def test_invalid_resolver_result_fails_closed():
    repository = FakeEventRepository()
    processor, _, _, verifier, purchase_service = make_processor(
        repository=repository,
        request_resolver=StubRequestResolver(request=object()),
    )

    with pytest.raises(TypeError, match="PaymentVerificationRequest"):
        process(processor)

    assert repository.status == "received"
    assert verifier.calls == []
    assert purchase_service.calls == []
    assert "processed" not in repository.calls


def test_resolver_exception_leaves_event_retryable():
    repository = FakeEventRepository()
    resolver = StubRequestResolver(
        error=RuntimeError("temporary resolver failure")
    )
    processor, _, _, verifier, purchase_service = make_processor(
        repository=repository,
        request_resolver=resolver,
    )

    with pytest.raises(RuntimeError, match="temporary resolver failure"):
        process(processor)

    assert repository.status == "received"
    assert "processed" not in repository.calls
    assert "rejected" not in repository.calls
    assert verifier.calls == []
    assert purchase_service.calls == []


def test_rejected_verification_marks_event_rejected_without_purchase():
    repository = FakeEventRepository()
    verifier = StubVerifier(
        PaymentVerificationResult(
            status=PaymentVerificationStatus.REJECTED,
            reason="payment amount mismatch",
        )
    )
    purchase_service = StubPurchaseService()
    processor, _, _, _, _ = make_processor(
        repository=repository,
        verifier=verifier,
        purchase_service=purchase_service,
    )

    result = process(processor)

    assert result.status is PaymentEventProcessingStatus.REJECTED
    assert result.reason == "payment amount mismatch"
    assert repository.status == "rejected"
    assert repository.failure_reason == "payment amount mismatch"
    assert purchase_service.calls == []


def test_busy_event_is_not_resolved_verified_or_applied():
    repository = FakeEventRepository(busy=True)
    processor, _, resolver, verifier, purchase_service = make_processor(
        repository=repository,
    )

    result = process(processor)

    assert result.status is PaymentEventProcessingStatus.BUSY
    assert resolver.calls == []
    assert verifier.calls == []
    assert purchase_service.calls == []
    assert repository.status == "received"


@pytest.mark.parametrize(
    ("stored_status", "expected_status"),
    [
        ("processed", PaymentEventProcessingStatus.ALREADY_PROCESSED),
        ("rejected", PaymentEventProcessingStatus.ALREADY_REJECTED),
    ],
)
def test_terminal_event_is_not_processed_again(stored_status, expected_status):
    repository = FakeEventRepository(status=stored_status)
    processor, _, resolver, verifier, purchase_service = make_processor(
        repository=repository,
    )

    result = process(processor)

    assert result.status is expected_status
    assert resolver.calls == []
    assert verifier.calls == []
    assert purchase_service.calls == []


def test_verifier_exception_leaves_event_retryable():
    repository = FakeEventRepository()
    verifier = StubVerifier(
        error=RuntimeError("temporary verifier failure")
    )
    processor, _, _, _, purchase_service = make_processor(
        repository=repository,
        verifier=verifier,
    )

    with pytest.raises(RuntimeError, match="temporary verifier failure"):
        process(processor)

    assert repository.status == "received"
    assert "processed" not in repository.calls
    assert "rejected" not in repository.calls
    assert purchase_service.calls == []


def test_purchase_failure_leaves_event_retryable():
    repository = FakeEventRepository()
    purchase_service = StubPurchaseService(
        error=RuntimeError("commercial transaction failed")
    )
    processor, _, _, _, _ = make_processor(
        repository=repository,
        purchase_service=purchase_service,
    )

    with pytest.raises(RuntimeError, match="commercial transaction failed"):
        process(processor)

    assert repository.status == "received"
    assert "processed" not in repository.calls
    assert "rejected" not in repository.calls


@pytest.mark.parametrize(
    "overrides",
    [
        {"provider": "different_provider"},
        {"provider_event_id": "different_event"},
        {"business_id": "different_business"},
        {"amount": Decimal("1.00")},
        {"currency": "USD"},
        {"paid_at": NOW - timedelta(seconds=1)},
        {"paid_at": NOW + timedelta(minutes=2)},
    ],
)
def test_inconsistent_verified_purchase_fails_closed(overrides):
    repository = FakeEventRepository()
    purchase = make_purchase(**overrides)
    verifier = StubVerifier(
        PaymentVerificationResult(
            status=PaymentVerificationStatus.VERIFIED,
            purchase=purchase,
        )
    )
    purchase_service = StubPurchaseService(make_purchase_result(purchase))
    processor, _, _, _, _ = make_processor(
        repository=repository,
        verifier=verifier,
        purchase_service=purchase_service,
    )

    with pytest.raises(ValueError):
        process(processor)

    assert purchase_service.calls == []
    assert repository.status == "received"
    assert "processed" not in repository.calls
    assert "rejected" not in repository.calls


def test_duplicate_commercial_purchase_completes_event_without_reactivation():
    repository = FakeEventRepository()
    purchase = make_purchase()
    purchase_service = StubPurchaseService(
        make_purchase_result(purchase, duplicate=True)
    )
    processor, _, _, _, _ = make_processor(
        repository=repository,
        purchase_service=purchase_service,
    )

    result = process(processor)

    assert result.status is PaymentEventProcessingStatus.DUPLICATE_PURCHASE
    assert result.purchase_result.duplicate is True
    assert repository.status == "processed"
    assert len(purchase_service.calls) == 1


def test_invalid_verifier_result_does_not_complete_event():
    repository = FakeEventRepository()
    processor, _, _, _, purchase_service = make_processor(
        repository=repository,
        verifier=StubVerifier(result=object()),
    )

    with pytest.raises(TypeError, match="PaymentVerificationResult"):
        process(processor)

    assert repository.status == "received"
    assert purchase_service.calls == []
    assert "processed" not in repository.calls


def test_invalid_purchase_application_result_does_not_complete_event():
    repository = FakeEventRepository()
    processor, _, _, _, _ = make_processor(
        repository=repository,
        purchase_service=StubPurchaseService(result=object()),
    )

    with pytest.raises(TypeError, match="PurchaseApplicationResult"):
        process(processor)

    assert repository.status == "received"
    assert "processed" not in repository.calls


def test_purchase_application_result_identity_must_match_purchase():
    repository = FakeEventRepository()
    purchase = make_purchase()
    wrong_result = PurchaseApplicationResult(
        business_id="another_business",
        provider=purchase.provider,
        provider_event_id=purchase.provider_event_id,
        processed=True,
        duplicate=False,
    )
    processor, _, _, _, _ = make_processor(
        repository=repository,
        purchase_service=StubPurchaseService(wrong_result),
    )

    with pytest.raises(ValueError, match="identity"):
        process(processor)

    assert repository.status == "received"
    assert "processed" not in repository.calls


def test_invalid_clock_value_fails_before_claim():
    repository = FakeEventRepository()
    processor, _, _, _, _ = make_processor(
        repository=repository,
        clock=lambda: "not-a-datetime",
    )

    with pytest.raises(TypeError, match="datetime"):
        process(processor)

    assert repository.calls == ["record"]


def test_naive_clock_value_fails_before_claim():
    repository = FakeEventRepository()
    processor, _, _, _, _ = make_processor(
        repository=repository,
        clock=lambda: datetime(2026, 11, 17, 10, 0),
    )

    with pytest.raises(ValueError, match="timezone-aware"):
        process(processor)

    assert repository.calls == ["record"]
