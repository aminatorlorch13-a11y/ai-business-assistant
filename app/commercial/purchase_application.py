from dataclasses import dataclass

from app.commercial.purchase import VerifiedPurchase
from app.commercial.purchase_record import PurchaseRecord
from app.commercial.transaction_factory import CommercialTransactionFactory


@dataclass(frozen=True)
class PurchaseApplicationResult:
    """Immutable result of processing one verified purchase."""

    business_id: str
    provider: str
    provider_event_id: str
    processed: bool
    duplicate: bool

    def __post_init__(self) -> None:
        for field_name, value in {
            "business_id": self.business_id,
            "provider": self.provider,
            "provider_event_id": self.provider_event_id,
        }.items():
            if not isinstance(value, str):
                raise TypeError(f"{field_name} must be a string.")
            if not value.strip():
                raise ValueError(f"{field_name} must be a non-empty string.")

        if not isinstance(self.processed, bool):
            raise TypeError("processed must be a boolean.")
        if not isinstance(self.duplicate, bool):
            raise TypeError("duplicate must be a boolean.")
        if self.processed == self.duplicate:
            raise ValueError(
                "processed and duplicate must represent distinct outcomes."
            )


class CommercialPurchaseService:
    """Authoritative application boundary for verified-purchase effects."""

    def __init__(
        self,
        transaction_factory: CommercialTransactionFactory,
    ) -> None:
        if not isinstance(transaction_factory, CommercialTransactionFactory):
            raise TypeError(
                "transaction_factory must implement CommercialTransactionFactory."
            )
        self._transaction_factory = transaction_factory

    def process(
        self,
        purchase: VerifiedPurchase,
        recorded_at,
        *,
        payment_attempt_id: str | None = None,
        provider_payment_id: str | None = None,
    ) -> PurchaseApplicationResult:
        """Apply a verified purchase, optionally settling its persisted attempt."""
        if not isinstance(purchase, VerifiedPurchase):
            raise TypeError("purchase must be a VerifiedPurchase.")

        if (payment_attempt_id is None) != (provider_payment_id is None):
            raise ValueError(
                "payment_attempt_id and provider_payment_id must be supplied together."
            )

        record = PurchaseRecord(
            purchase=purchase,
            recorded_at=recorded_at,
        )

        transaction = self._transaction_factory.begin()
        try:
            if payment_attempt_id is not None:
                settle = getattr(
                    transaction,
                    "settle_subscription_payment",
                    None,
                )
                if not callable(settle):
                    raise TypeError(
                        "The commercial transaction must implement "
                        "settle_subscription_payment() for payment attempts."
                    )

                accepted = settle(
                    record,
                    payment_attempt_id=payment_attempt_id,
                    provider_payment_id=provider_payment_id,
                )
            else:
                accepted = transaction.record_purchase_once(record)
                if accepted:
                    transaction.activate_business(purchase.business_id)
                    transaction.record_paid_business(purchase.business_id)

            if not accepted:
                transaction.rollback()
                return PurchaseApplicationResult(
                    business_id=purchase.business_id,
                    provider=purchase.provider,
                    provider_event_id=purchase.provider_event_id,
                    processed=False,
                    duplicate=True,
                )

        except Exception:
            transaction.rollback()
            raise

        transaction.commit()

        return PurchaseApplicationResult(
            business_id=purchase.business_id,
            provider=purchase.provider,
            provider_event_id=purchase.provider_event_id,
            processed=True,
            duplicate=False,
        )
