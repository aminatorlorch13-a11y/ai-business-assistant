from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True)
class PaymentVerificationRequest:
    """Trusted payment expectations loaded from application-side records."""

    business_id: str
    expected_amount: Decimal
    expected_currency: str
    requested_at: datetime
    expected_provider_payment_id: str | None = None
    payment_attempt_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.business_id, str) or not self.business_id.strip():
            raise ValueError("business_id must be a non-empty string.")

        if not isinstance(self.expected_amount, Decimal):
            raise TypeError("expected_amount must be a Decimal.")
        if (
            not self.expected_amount.is_finite()
            or self.expected_amount <= Decimal("0")
        ):
            raise ValueError("expected_amount must be finite and greater than zero.")

        if (
            not isinstance(self.expected_currency, str)
            or len(self.expected_currency) != 3
            or not self.expected_currency.isascii()
            or not self.expected_currency.isalpha()
            or self.expected_currency.upper() != self.expected_currency
        ):
            raise ValueError("expected_currency must be a three-letter uppercase code.")

        if not isinstance(self.requested_at, datetime):
            raise TypeError("requested_at must be a datetime.")
        if (
            self.requested_at.tzinfo is None
            or self.requested_at.utcoffset() is None
        ):
            raise ValueError("requested_at must be timezone-aware.")

        if self.expected_provider_payment_id is not None:
            value = self.expected_provider_payment_id
            if not isinstance(value, str) or not value.strip() or len(value) > 256:
                raise ValueError(
                    "expected_provider_payment_id must be a non-empty string "
                    "of at most 256 characters."
                )
        if self.payment_attempt_id is not None:
            value = self.payment_attempt_id
            if not isinstance(value, str) or not value.strip() or len(value) > 128:
                raise ValueError(
                    "payment_attempt_id must be a non-empty string "
                    "of at most 128 characters."
                )
