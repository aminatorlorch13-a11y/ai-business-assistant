from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Callable

from app.commercial.purchase import VerifiedPurchase
from app.commercial.purchase_application import (
    CommercialPurchaseService,
    PurchaseApplicationResult,
)
from app.payment.event import PaymentProviderEvent
from app.payment.request import PaymentVerificationRequest
from app.payment.verification import (
    PaymentVerificationResult,
    PaymentVerificationStatus,
)
from app.payment.verifier import PaymentVerifier


class PaymentEventProcessingStatus(str, Enum):
    PROCESSED = "processed"
    DUPLICATE_PURCHASE = "duplicate_purchase"
    REJECTED = "rejected"
    BUSY = "busy"
    ALREADY_PROCESSED = "already_processed"
    ALREADY_REJECTED = "already_rejected"


@dataclass(frozen=True)
class PaymentEventProcessingResult:
    provider: str
    event_id: str
    status: PaymentEventProcessingStatus
    reason: str | None = None
    purchase_result: PurchaseApplicationResult | None = None


class PaymentEventProcessor:
    """Process authenticated events using expectations resolved from local state."""

    def __init__(
        self,
        *,
        event_repository,
        request_resolver,
        verifier: PaymentVerifier,
        purchase_service: CommercialPurchaseService,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        required_repository_methods = (
            "record_authenticated_event",
            "claim_event",
            "get_event",
            "mark_processed",
            "mark_rejected",
        )
        for method_name in required_repository_methods:
            if not callable(getattr(event_repository, method_name, None)):
                raise TypeError(
                    f"event_repository must implement {method_name}()."
                )

        if not callable(getattr(request_resolver, "resolve", None)):
            raise TypeError("request_resolver must implement resolve().")
        if not callable(getattr(verifier, "verify", None)):
            raise TypeError("verifier must implement verify().")
        if not callable(getattr(purchase_service, "process", None)):
            raise TypeError("purchase_service must implement process().")
        if clock is not None and not callable(clock):
            raise TypeError("clock must be callable.")

        self._event_repository = event_repository
        self._request_resolver = request_resolver
        self._verifier = verifier
        self._purchase_service = purchase_service
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def process_authenticated_delivery(
        self,
        event: PaymentProviderEvent,
        *,
        lease_duration: timedelta = timedelta(minutes=2),
    ) -> PaymentEventProcessingResult:
        """Process an authenticated delivery; never accept caller-supplied pricing."""
        if not isinstance(event, PaymentProviderEvent):
            raise TypeError("event must be a PaymentProviderEvent.")

        provider = event.provider
        event_id = event.event_id

        self._event_repository.record_authenticated_event(event)
        claim = self._event_repository.claim_event(
            provider=provider,
            event_id=event_id,
            claimed_at=self._now(),
            lease_duration=lease_duration,
        )

        if claim is None:
            existing = self._event_repository.get_event(
                provider=provider, event_id=event_id
            )
            if existing is None:
                raise RuntimeError(
                    "Payment event disappeared after it was recorded."
                )

            status = existing.get("status")
            if status == "processed":
                return self._result(
                    event, PaymentEventProcessingStatus.ALREADY_PROCESSED
                )
            if status == "rejected":
                return self._result(
                    event,
                    PaymentEventProcessingStatus.ALREADY_REJECTED,
                    reason=existing.get("failure_reason"),
                )
            return self._result(event, PaymentEventProcessingStatus.BUSY)

        claim_token = claim.get("claim_token")
        if not isinstance(claim_token, str) or not claim_token:
            raise RuntimeError("Event repository returned an invalid claim token.")

        request = self._request_resolver.resolve(event)
        if request is None:
            reason = "no active payment attempt matches the provider payment reference"
            self._event_repository.mark_rejected(
                provider=provider,
                event_id=event_id,
                reason=reason,
                processed_at=self._now(),
                claim_token=claim_token,
            )
            return self._result(
                event, PaymentEventProcessingStatus.REJECTED, reason=reason
            )

        if not isinstance(request, PaymentVerificationRequest):
            raise TypeError(
                "request_resolver must return PaymentVerificationRequest or None."
            )

        verification = self._verifier.verify(event, request)
        if not isinstance(verification, PaymentVerificationResult):
            raise TypeError("verifier must return PaymentVerificationResult.")

        if verification.status is PaymentVerificationStatus.REJECTED:
            self._event_repository.mark_rejected(
                provider=provider,
                event_id=event_id,
                reason=verification.reason,
                processed_at=self._now(),
                claim_token=claim_token,
            )
            return self._result(
                event,
                PaymentEventProcessingStatus.REJECTED,
                reason=verification.reason,
            )

        purchase = verification.purchase
        self._validate_purchase(purchase, event, request)

        settlement_kwargs = {}
        if request.payment_attempt_id is not None:
            if request.expected_provider_payment_id is None:
                raise ValueError(
                    "A payment attempt requires its expected provider payment ID."
                )
            settlement_kwargs = {
                "payment_attempt_id": request.payment_attempt_id,
                "provider_payment_id": request.expected_provider_payment_id,
            }

        purchase_result = self._purchase_service.process(
            purchase,
            recorded_at=self._now(),
            **settlement_kwargs,
        )
        if not isinstance(purchase_result, PurchaseApplicationResult):
            raise TypeError(
                "purchase_service must return PurchaseApplicationResult."
            )
        if (
            purchase_result.provider != purchase.provider
            or purchase_result.provider_event_id != purchase.provider_event_id
            or purchase_result.business_id != purchase.business_id
        ):
            raise ValueError(
                "Purchase application result identity does not match "
                "the verified purchase."
            )

        self._event_repository.mark_processed(
            provider=provider,
            event_id=event_id,
            processed_at=self._now(),
            claim_token=claim_token,
        )

        status = (
            PaymentEventProcessingStatus.DUPLICATE_PURCHASE
            if purchase_result.duplicate
            else PaymentEventProcessingStatus.PROCESSED
        )
        return self._result(
            event, status, purchase_result=purchase_result
        )

    def _now(self) -> datetime:
        value = self._clock()
        if not isinstance(value, datetime):
            raise TypeError("clock must return a datetime.")
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("clock must return a timezone-aware datetime.")
        return value

    @staticmethod
    def _validate_purchase(
        purchase: VerifiedPurchase,
        event: PaymentProviderEvent,
        request: PaymentVerificationRequest,
    ) -> None:
        if not isinstance(purchase, VerifiedPurchase):
            raise TypeError(
                "verified result must contain a VerifiedPurchase."
            )
        if purchase.provider != event.provider:
            raise ValueError("Verified purchase provider does not match the event.")
        if purchase.provider_event_id != event.event_id:
            raise ValueError("Verified purchase event ID does not match the event.")
        if purchase.business_id != request.business_id:
            raise ValueError(
                "Verified purchase business does not match the request."
            )
        if purchase.amount != request.expected_amount:
            raise ValueError(
                "Verified purchase amount does not match the request."
            )
        if purchase.currency != request.expected_currency:
            raise ValueError(
                "Verified purchase currency does not match the request."
            )
        if purchase.paid_at < request.requested_at:
            raise ValueError("Payment timestamp predates the payment request.")
        if purchase.paid_at > event.received_at:
            raise ValueError(
                "Payment timestamp occurs after event receipt."
            )

    @staticmethod
    def _result(
        event: PaymentProviderEvent,
        status: PaymentEventProcessingStatus,
        *,
        reason: str | None = None,
        purchase_result: PurchaseApplicationResult | None = None,
    ) -> PaymentEventProcessingResult:
        return PaymentEventProcessingResult(
            provider=event.provider,
            event_id=event.event_id,
            status=status,
            reason=reason,
            purchase_result=purchase_result,
        )
