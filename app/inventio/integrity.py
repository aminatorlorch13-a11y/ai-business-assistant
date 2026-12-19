"""Canonical cryptographic integrity helpers for INVENTIO evidence."""

import hashlib
import json
from collections.abc import Mapping
from typing import Any


def calculate_evidence_integrity_sha256(
    evidence_fields: Mapping[str, Any],
    previous_integrity_sha256: str | None,
) -> str:
    """Hash canonical evidence content together with its preceding chain hash."""
    payload = {
        "evidence_id": evidence_fields["evidence_id"],
        "version": evidence_fields["version"],
        "business_id": evidence_fields["business_id"],
        "investigation_id": evidence_fields["investigation_id"],
        "evidence_type": evidence_fields["evidence_type"],
        "source": evidence_fields["source"],
        "description": evidence_fields["description"],
        "content_sha256": str(evidence_fields["content_sha256"]).lower(),
        "verification_level": evidence_fields["verification_level"],
        "independently_verified": bool(evidence_fields["independently_verified"]),
        "metadata": dict(evidence_fields.get("metadata") or {}),
        "recorded_at": evidence_fields.get("recorded_at"),
        "previous_integrity_sha256": previous_integrity_sha256,
    }
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()
