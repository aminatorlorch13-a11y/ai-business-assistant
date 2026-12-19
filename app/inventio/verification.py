from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

from app.inventio.domain import EvidenceRecord, EvidenceType, VerificationLevel


@dataclass(frozen=True)
class VerificationReceipt:
    business_id: str
    investigation_id: str
    evidence_id: str
    evidence_version: int
    evidence_content_sha256: str
    verification_level: VerificationLevel
    verifier_id: str
    verified_at: datetime
    reference: str


class TrustedEvidenceVerifier(Protocol):
    def verify(
        self,
        *,
        evidence: EvidenceRecord,
        evidence_integrity_valid: bool,
    ) -> VerificationReceipt | None:
        ...


class InventioVerificationService:
    """Accepts verification only from an injected trusted verifier."""

    def __init__(self, verifier: TrustedEvidenceVerifier) -> None:
        if not callable(getattr(verifier, "verify", None)):
            raise TypeError("verifier must provide verify().")
        self._verifier = verifier

    def verify(
        self,
        evidence: EvidenceRecord,
        *,
        evidence_integrity_valid: bool,
    ) -> VerificationReceipt:
        if not isinstance(evidence, EvidenceRecord):
            raise TypeError("evidence must be an EvidenceRecord.")
        if evidence_integrity_valid is not True:
            raise PermissionError("Evidence integrity has not been established.")

        receipt = self._verifier.verify(
            evidence=evidence,
            evidence_integrity_valid=True,
        )
        if not isinstance(receipt, VerificationReceipt):
            raise PermissionError("Trusted verifier did not issue a valid receipt.")

        if (
            receipt.business_id != evidence.business_id
            or receipt.investigation_id != evidence.investigation_id
            or receipt.evidence_id != evidence.evidence_id
            or receipt.evidence_version != evidence.version
            or receipt.evidence_content_sha256 != evidence.content_sha256
        ):
            raise PermissionError("Verification receipt does not match the evidence.")

        if (
            not isinstance(receipt.verifier_id, str)
            or not receipt.verifier_id.strip()
            or not isinstance(receipt.reference, str)
            or not receipt.reference.strip()
            or not isinstance(receipt.verified_at, datetime)
            or receipt.verified_at.tzinfo is None
            or receipt.verified_at.utcoffset() is None
            or receipt.verified_at > datetime.now(timezone.utc)
        ):
            raise PermissionError("Verification receipt is incomplete or invalid.")

        if receipt.verification_level in {
            VerificationLevel.VERIFIED_IN_REAL_WORLD,
            VerificationLevel.VERIFIED_IN_LAB,
        } and evidence.evidence_type not in {
            EvidenceType.PHYSICAL_TEST,
            EvidenceType.LAB_RESULT,
        }:
            raise PermissionError("Evidence type does not support this verification level.")

        if receipt.verification_level is VerificationLevel.VERIFIED_IN_CODE:
            if evidence.evidence_type is not EvidenceType.TEST_RESULT:
                raise PermissionError("Code verification requires test-result evidence.")

        if receipt.verification_level is VerificationLevel.VERIFIED_IN_SIMULATION:
            if evidence.evidence_type is not EvidenceType.SIMULATION:
                raise PermissionError("Simulation verification requires simulation evidence.")

        return receipt
