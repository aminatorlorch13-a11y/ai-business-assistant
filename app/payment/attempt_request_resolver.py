from datetime import datetime
from decimal import Decimal

from app.payment.event import PaymentProviderEvent
from app.payment.fact_extractor import PaymentFactExtractor
from app.payment.facts import PaymentFacts
from app.payment.request import PaymentVerificationRequest


class PaymentAttemptRequestResolver:
    """Resolve trusted verification expectations from a persisted payment attempt.

    The provider payment reference is used only as a lookup key. Business,
    amount, currency and request time always come from the local database.
    """

    _ELIGIBLE_STATUSES = {"created", "checkout_created", "pending", "settled"}

    def __init__(self, *, attempt_repository, fact_extractor: PaymentFactExtractor):
        if not callable(
            getattr(attempt_repository, "get_by_provider_payment_id", None)
        ):
            raise TypeError(
                "attempt_repository must implement get_by_provider_payment_id()."
            )
        if not isinstance(fact_extractor, PaymentFactExtractor):
            raise TypeError("fact_extractor must be a PaymentFactExtractor.")

        self._attempt_repository = attempt_repository
        self._fact_extractor = fact_extractor

    def resolve(
        self, event: PaymentProviderEvent
    ) -> PaymentVerificationRequest | None:
        if not isinstance(event, PaymentProviderEvent):
            raise TypeError("event must be a PaymentProviderEvent.")

        facts = self._fact_extractor.extract(event)
        if not isinstance(facts, PaymentFacts):
            raise TypeError("fact extractor must return PaymentFacts.")

        payment_id = facts.provider_payment_id
        if payment_id is None:
            return None

        attempt = self._attempt_repository.get_by_provider_payment_id(
            provider=event.provider,
            provider_payment_id=payment_id,
        )
        if attempt is None:
            return None

        if (
            attempt["provider"] != event.provider
            or attempt["provider_payment_id"] != payment_id
            or attempt["status"] not in self._ELIGIBLE_STATUSES
        ):
            return None

        try:
            amount = Decimal(attempt["amount"])
            requested_at = datetime.fromisoformat(attempt["created_at"])
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError(
                "Persisted payment attempt contains invalid verification data."
            ) from exc

        if requested_at.tzinfo is None or requested_at.utcoffset() is None:
            raise RuntimeError(
                "Persisted payment attempt creation time is not timezone-aware."
            )

        return PaymentVerificationRequest(
            business_id=attempt["business_id"],
            expected_amount=amount,
            expected_currency=attempt["currency"],
            requested_at=requested_at,
            expected_provider_payment_id=payment_id,
            payment_attempt_id=attempt['attempt_id'],
        )
