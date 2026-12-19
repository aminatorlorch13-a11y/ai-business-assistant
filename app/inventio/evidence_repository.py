from __future__ import annotations

import json
from datetime import datetime, timezone

from app.inventio.domain import EvidenceRecord
from app.inventio.integrity import calculate_evidence_integrity_sha256
from app.persistence.database import SQLiteDatabase


class SQLiteInventioEvidenceRepository:
    """Append-only evidence storage, always scoped by business_id."""

    def __init__(self, database: SQLiteDatabase) -> None:
        if not isinstance(database, SQLiteDatabase):
            raise TypeError("database must be a SQLiteDatabase.")
        self._database = database

    @property
    def database(self) -> SQLiteDatabase:
        return self._database

    def append(self, evidence: EvidenceRecord) -> EvidenceRecord:
        """Append the next immutable version of an evidence record."""
        if not isinstance(evidence, EvidenceRecord):
            raise TypeError("evidence must be an EvidenceRecord.")

        recorded_at = (
            evidence.recorded_at.astimezone(timezone.utc).isoformat()
            if evidence.recorded_at is not None
            else datetime.now(timezone.utc).isoformat()
        )
        metadata_json = json.dumps(
            dict(evidence.metadata or {}),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )

        with self._database.transaction() as connection:
            business = connection.execute(
                "SELECT 1 FROM businesses WHERE business_id = ?",
                (evidence.business_id,),
            ).fetchone()
            if business is None:
                raise ValueError("business_id does not reference an existing business.")

            latest = connection.execute(
                """
                SELECT version, integrity_sha256
                FROM inventio_evidence
                WHERE business_id = ?
                  AND investigation_id = ?
                  AND evidence_id = ?
                ORDER BY version DESC
                LIMIT 1
                """,
                (
                    evidence.business_id,
                    evidence.investigation_id,
                    evidence.evidence_id,
                ),
            ).fetchone()
            expected_version = (latest["version"] if latest else 0) + 1
            if evidence.version != expected_version:
                raise ValueError(
                    f"Evidence version must be {expected_version}; "
                    f"received {evidence.version}."
                )

            previous_hash = latest["integrity_sha256"] if latest else None
            integrity_fields = {
                "evidence_id": evidence.evidence_id,
                "version": evidence.version,
                "business_id": evidence.business_id,
                "investigation_id": evidence.investigation_id,
                "evidence_type": evidence.evidence_type.value,
                "source": evidence.source,
                "description": evidence.description,
                "content_sha256": evidence.content_sha256.lower(),
                "verification_level": evidence.verification_level.value,
                "independently_verified": evidence.independently_verified,
                "metadata": dict(evidence.metadata or {}),
                "recorded_at": recorded_at,
            }
            integrity_hash = calculate_evidence_integrity_sha256(
                integrity_fields, previous_hash
            )
            connection.execute(
                """
                INSERT INTO inventio_evidence (
                    evidence_id, version, business_id, investigation_id,
                    evidence_type, source, description, content_sha256,
                    verification_level, independently_verified,
                    metadata_json, recorded_at, previous_integrity_sha256,
                    integrity_sha256
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    evidence.evidence_id,
                    evidence.version,
                    evidence.business_id,
                    evidence.investigation_id,
                    evidence.evidence_type.value,
                    evidence.source,
                    evidence.description,
                    evidence.content_sha256.lower(),
                    evidence.verification_level.value,
                    int(evidence.independently_verified),
                    metadata_json,
                    recorded_at,
                    previous_hash,
                    integrity_hash,
                ),
            )

        return EvidenceRecord(
            evidence_id=evidence.evidence_id,
            business_id=evidence.business_id,
            investigation_id=evidence.investigation_id,
            evidence_type=evidence.evidence_type,
            source=evidence.source,
            description=evidence.description,
            content_sha256=evidence.content_sha256.lower(),
            verification_level=evidence.verification_level,
            independently_verified=evidence.independently_verified,
            metadata=dict(evidence.metadata or {}),
            version=evidence.version,
            recorded_at=datetime.fromisoformat(recorded_at),
            integrity_sha256=integrity_hash,
            previous_integrity_sha256=previous_hash,
        )

    def append_version(self, evidence: EvidenceRecord) -> EvidenceRecord:
        """Append a later version; the caller must provide its next version number."""
        if not isinstance(evidence, EvidenceRecord):
            raise TypeError("evidence must be an EvidenceRecord.")
        if evidence.version < 2:
            raise ValueError("append_version requires version 2 or later.")
        return self.append(evidence)

    def verify_integrity(
        self,
        business_id: str,
        investigation_id: str,
        evidence_id: str,
    ) -> bool:
        """Recalculate and verify every hash and link in an evidence history."""
        self._validate_scope(business_id, investigation_id, evidence_id)

        with self._database.connection() as connection:
            rows = connection.execute(
                """
                SELECT *
                FROM inventio_evidence
                WHERE business_id = ?
                  AND investigation_id = ?
                  AND evidence_id = ?
                ORDER BY version ASC
                """,
                (business_id, investigation_id, evidence_id),
            ).fetchall()

        if not rows:
            return False

        previous_hash = None
        expected_version = 1

        for row in rows:
            if row["version"] != expected_version:
                return False
            if row["previous_integrity_sha256"] != previous_hash:
                return False

            try:
                fields = {
                    "evidence_id": row["evidence_id"],
                    "version": row["version"],
                    "business_id": row["business_id"],
                    "investigation_id": row["investigation_id"],
                    "evidence_type": row["evidence_type"],
                    "source": row["source"],
                    "description": row["description"],
                    "content_sha256": row["content_sha256"],
                    "verification_level": row["verification_level"],
                    "independently_verified": bool(row["independently_verified"]),
                    "metadata": json.loads(row["metadata_json"]),
                    "recorded_at": row["recorded_at"],
                }
                calculated_hash = calculate_evidence_integrity_sha256(
                    fields, previous_hash
                )
            except (KeyError, TypeError, ValueError):
                return False

            if calculated_hash != row["integrity_sha256"]:
                return False

            previous_hash = calculated_hash
            expected_version += 1

        return True

    def get(
        self,
        business_id: str,
        investigation_id: str,
        evidence_id: str,
        *,
        version: int | None = None,
    ) -> EvidenceRecord | None:
        self._validate_scope(business_id, investigation_id, evidence_id)
        if version is not None:
            if not isinstance(version, int) or isinstance(version, bool):
                raise TypeError("version must be an integer or None.")
            if version < 1:
                raise ValueError("version must be at least 1.")

        with self._database.connection() as connection:
            if version is None:
                row = connection.execute(
                    """
                    SELECT * FROM inventio_evidence
                    WHERE business_id = ?
                      AND investigation_id = ?
                      AND evidence_id = ?
                    ORDER BY version DESC
                    LIMIT 1
                    """,
                    (business_id, investigation_id, evidence_id),
                ).fetchone()
            else:
                row = connection.execute(
                    """
                    SELECT * FROM inventio_evidence
                    WHERE business_id = ?
                      AND investigation_id = ?
                      AND evidence_id = ?
                      AND version = ?
                    """,
                    (business_id, investigation_id, evidence_id, version),
                ).fetchone()
        return self._row_to_evidence(row) if row else None

    def get_version(
        self,
        business_id: str,
        investigation_id: str,
        evidence_id: str,
        version: int,
    ) -> EvidenceRecord | None:
        return self.get(
            business_id,
            investigation_id,
            evidence_id,
            version=version,
        )

    def list_for_investigation(
        self,
        business_id: str,
        investigation_id: str,
        *,
        limit: int = 100,
    ) -> list[EvidenceRecord]:
        self._validate_scope(business_id, investigation_id)
        if not isinstance(limit, int) or isinstance(limit, bool):
            raise TypeError("limit must be an integer.")
        if not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500.")

        with self._database.connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM inventio_evidence
                WHERE business_id = ? AND investigation_id = ?
                ORDER BY recorded_at ASC, evidence_id ASC, version ASC
                LIMIT ?
                """,
                (business_id, investigation_id, limit),
            ).fetchall()
        return [self._row_to_evidence(row) for row in rows]

    @staticmethod
    def _validate_scope(*values: str) -> None:
        for value in values:
            if not isinstance(value, str):
                raise TypeError("scope identifiers must be strings.")
            if not value.strip():
                raise ValueError("scope identifiers cannot be empty.")
            if len(value) > 128:
                raise ValueError("scope identifier is too long.")

    @staticmethod
    def _row_to_evidence(row: object) -> EvidenceRecord:
        from app.inventio.domain import EvidenceType, VerificationLevel

        return EvidenceRecord(
            evidence_id=row["evidence_id"],
            business_id=row["business_id"],
            investigation_id=row["investigation_id"],
            evidence_type=EvidenceType(row["evidence_type"]),
            source=row["source"],
            description=row["description"],
            content_sha256=row["content_sha256"],
            verification_level=VerificationLevel(row["verification_level"]),
            independently_verified=bool(row["independently_verified"]),
            metadata=json.loads(row["metadata_json"]),
            version=row["version"],
            recorded_at=datetime.fromisoformat(row["recorded_at"]),
            integrity_sha256=row["integrity_sha256"],
            previous_integrity_sha256=row["previous_integrity_sha256"],
        )
