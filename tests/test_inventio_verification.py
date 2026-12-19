from datetime import datetime, timezone

import pytest

from app.inventio.domain import (
    EvidenceRecord,
    EvidenceType,
    VerificationLevel,
)
from app.inventio.verification import (
    InventioVerificationService,
    VerificationReceipt,
)


def make_evidence():
    return EvidenceRecord(
        evidence_id="evidence-1",
        business_id="business-1",
        investigation_id="investigation-1",
        evidence_type=EvidenceType.PHYSICAL_TEST,
        source="independent-lab",
        description="Physical test report",
        content_sha256="a" * 64,
        verification_level=VerificationLevel.NONE,
    )


class TrustedVerifier:
    def verify(self, *, evidence, evidence_integrity_valid):
        return VerificationReceipt(
            business_id=evidence.business_id,
            investigation_id=evidence.investigation_id,
            evidence_id=evidence.evidence_id,
            evidence_version=evidence.version,
            evidence_content_sha256=evidence.content_sha256,
            verification_level=VerificationLevel.VERIFIED_IN_REAL_WORLD,
            verifier_id="independent-lab-1",
            verified_at=datetime.now(timezone.utc),
            reference="lab-report-123",
        )


def test_trusted_verifier_returns_evidence_bound_receipt():
    evidence = make_evidence()
    service = InventioVerificationService(TrustedVerifier())

    receipt = service.verify(evidence, evidence_integrity_valid=True)

    assert receipt.evidence_id == evidence.evidence_id
    assert receipt.verification_level is VerificationLevel.VERIFIED_IN_REAL_WORLD


def test_invalid_integrity_blocks_verification():
    service = InventioVerificationService(TrustedVerifier())

    with pytest.raises(PermissionError, match="integrity"):
        service.verify(make_evidence(), evidence_integrity_valid=False)


def test_receipt_for_different_evidence_is_rejected():
    class MismatchedVerifier:
        def verify(self, *, evidence, evidence_integrity_valid):
            receipt = TrustedVerifier().verify(
                evidence=evidence,
                evidence_integrity_valid=evidence_integrity_valid,
            )
            return VerificationReceipt(
                business_id=receipt.business_id,
                investigation_id=receipt.investigation_id,
                evidence_id="different-evidence",
                evidence_version=receipt.evidence_version,
                evidence_content_sha256=receipt.evidence_content_sha256,
                verification_level=receipt.verification_level,
                verifier_id=receipt.verifier_id,
                verified_at=receipt.verified_at,
                reference=receipt.reference,
            )

    service = InventioVerificationService(MismatchedVerifier())

    with pytest.raises(PermissionError, match="does not match"):
        service.verify(make_evidence(), evidence_integrity_valid=True)


def test_missing_receipt_is_rejected():
    class NoReceiptVerifier:
        def verify(self, *, evidence, evidence_integrity_valid):
            return None

    service = InventioVerificationService(NoReceiptVerifier())

    with pytest.raises(PermissionError, match="valid receipt"):
        service.verify(make_evidence(), evidence_integrity_valid=True)
