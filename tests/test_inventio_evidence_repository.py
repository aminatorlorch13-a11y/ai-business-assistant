import sqlite3

import pytest

from app.inventio.domain import EvidenceRecord, EvidenceType, VerificationLevel
import app.persistence.database as persistence_database
from app.inventio.evidence_repository import SQLiteInventioEvidenceRepository
from app.persistence.database import SCHEMA_VERSION, SQLiteDatabase


def make_database(tmp_path):
    database = SQLiteDatabase(tmp_path / "inventio.sqlite3")
    database.initialize()
    with database.transaction() as connection:
        connection.execute(
            """
            INSERT INTO businesses(
                business_id, name, owner_name, assistant_name, assistant_voice
            ) VALUES (?, ?, ?, ?, ?)
            """,
            ("business-1", "Test Business", "Owner", "Assistant", "default"),
        )
    return database


def make_evidence(**overrides):
    values = {
        "evidence_id": "evidence-1",
        "business_id": "business-1",
        "investigation_id": "investigation-1",
        "evidence_type": EvidenceType.SOURCE,
        "source": "test-source",
        "description": "A recorded source",
        "content_sha256": "a" * 64,
        "verification_level": VerificationLevel.RESEARCH_SUPPORTED,
    }
    values.update(overrides)
    return EvidenceRecord(**values)


def test_schema_migrates_and_persists_evidence(tmp_path):
    assert SCHEMA_VERSION == 47
    database = make_database(tmp_path)
    repository = SQLiteInventioEvidenceRepository(database)
    evidence = make_evidence(metadata={"origin": "test"})

    repository.append(evidence)
    loaded = repository.get("business-1", "investigation-1", "evidence-1")

    assert loaded is not None
    assert loaded.evidence_id == evidence.evidence_id
    assert loaded.business_id == evidence.business_id
    assert loaded.investigation_id == evidence.investigation_id
    assert loaded.content_sha256 == evidence.content_sha256
    assert loaded.metadata == {"origin": "test"}
    assert loaded.version == 1
    assert loaded.integrity_sha256 is not None
    assert len(loaded.integrity_sha256) == 64
    assert loaded.previous_integrity_sha256 is None
    assert repository.verify_integrity(
        "business-1", "investigation-1", "evidence-1"
    )


def test_evidence_is_scoped_to_business_and_investigation(tmp_path):
    repository = SQLiteInventioEvidenceRepository(make_database(tmp_path))
    repository.append(make_evidence())

    assert repository.get("business-2", "investigation-1", "evidence-1") is None
    assert repository.get("business-1", "investigation-2", "evidence-1") is None


def test_duplicate_evidence_id_is_rejected(tmp_path):
    repository = SQLiteInventioEvidenceRepository(make_database(tmp_path))
    repository.append(make_evidence())

    with pytest.raises(ValueError, match="must be 2"):
        repository.append(make_evidence())


def test_unknown_business_is_rejected(tmp_path):
    repository = SQLiteInventioEvidenceRepository(make_database(tmp_path))

    with pytest.raises(ValueError, match="business_id"):
        repository.append(make_evidence(business_id="missing-business"))


def test_database_prevents_evidence_update_and_delete(tmp_path):
    database = make_database(tmp_path)
    repository = SQLiteInventioEvidenceRepository(database)
    repository.append(make_evidence())

    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        with database.transaction() as connection:
            connection.execute(
                "UPDATE inventio_evidence SET description = 'tampered'"
            )

    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        with database.transaction() as connection:
            connection.execute("DELETE FROM inventio_evidence")


def test_investigation_listing_returns_only_requested_scope(tmp_path):
    repository = SQLiteInventioEvidenceRepository(make_database(tmp_path))
    repository.append(make_evidence())
    repository.append(make_evidence(
        evidence_id="evidence-2",
        investigation_id="investigation-2",
    ))

    records = repository.list_for_investigation("business-1", "investigation-1")
    assert [item.evidence_id for item in records] == ["evidence-1"]


def test_evidence_versions_are_immutable_and_retrievable(tmp_path):
    repository = SQLiteInventioEvidenceRepository(make_database(tmp_path))

    first = repository.append(make_evidence())
    second = repository.append_version(
        make_evidence(version=2, description="Updated source description")
    )

    assert first.version == 1
    assert second.version == 2
    assert second.recorded_at is not None
    assert repository.get(
        "business-1", "investigation-1", "evidence-1"
    ) == second
    assert repository.get_version(
        "business-1", "investigation-1", "evidence-1", 1
    ) == first
    assert repository.get_version(
        "business-1", "investigation-1", "evidence-1", 2
    ) == second


def test_evidence_versions_must_be_sequential(tmp_path):
    repository = SQLiteInventioEvidenceRepository(make_database(tmp_path))
    repository.append(make_evidence())

    with pytest.raises(ValueError, match="must be 2"):
        repository.append(make_evidence(version=3))

    with pytest.raises(ValueError, match="must be 2"):
        repository.append(make_evidence(version=1))


def test_v44_evidence_is_preserved_as_version_one_during_migration(
    tmp_path, monkeypatch
):
    database = SQLiteDatabase(tmp_path / "legacy-inventio.sqlite3")

    monkeypatch.setattr(persistence_database, "SCHEMA_VERSION", 44)
    database.initialize()

    recorded_at = "2026-12-01T12:00:00+00:00"
    with database.transaction() as connection:
        connection.execute(
            """
            INSERT INTO businesses(
                business_id, name, owner_name, assistant_name, assistant_voice
            ) VALUES (?, ?, ?, ?, ?)
            """,
            ("business-1", "Test Business", "Owner", "Assistant", "default"),
        )
        connection.execute(
            """
            INSERT INTO inventio_evidence (
                evidence_id, business_id, investigation_id, evidence_type,
                source, description, content_sha256, verification_level,
                independently_verified, metadata_json, recorded_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "legacy-evidence",
                "business-1",
                "investigation-1",
                "source",
                "legacy-source",
                "Evidence created under schema 44",
                "b" * 64,
                "research_supported",
                0,
                '{"origin":"v44"}',
                recorded_at,
            ),
        )

    monkeypatch.setattr(persistence_database, "SCHEMA_VERSION", 46)
    database.initialize()

    repository = SQLiteInventioEvidenceRepository(database)
    migrated = repository.get(
        "business-1", "investigation-1", "legacy-evidence"
    )

    assert migrated is not None
    assert migrated.version == 1
    assert migrated.description == "Evidence created under schema 44"
    assert migrated.metadata == {"origin": "v44"}
    assert migrated.recorded_at.isoformat() == recorded_at
    assert migrated.integrity_sha256 is not None
    assert len(migrated.integrity_sha256) == 64
    assert migrated.previous_integrity_sha256 is None
    assert repository.verify_integrity(
        "business-1", "investigation-1", "legacy-evidence"
    )

    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        with database.transaction() as connection:
            connection.execute(
                "DELETE FROM inventio_evidence WHERE evidence_id = ?",
                ("legacy-evidence",),
            )


def test_evidence_versions_form_a_valid_integrity_chain(tmp_path):
    repository = SQLiteInventioEvidenceRepository(make_database(tmp_path))

    first = repository.append(make_evidence())
    second = repository.append(make_evidence(version=2))

    assert first.integrity_sha256 is not None
    assert second.integrity_sha256 is not None
    assert second.version == 2
    assert second.previous_integrity_sha256 == first.integrity_sha256
    assert second.integrity_sha256 != first.integrity_sha256
    assert repository.verify_integrity(
        "business-1", "investigation-1", "evidence-1"
    )


def test_integrity_verification_detects_modified_evidence(tmp_path):
    database = make_database(tmp_path)
    repository = SQLiteInventioEvidenceRepository(database)
    repository.append(make_evidence())

    with database.connection() as conn:
        conn.execute("DROP TRIGGER inventio_evidence_no_update")
        conn.execute(
            """
            UPDATE inventio_evidence
            SET description = ?
            WHERE business_id = ?
              AND investigation_id = ?
              AND evidence_id = ?
              AND version = 1
            """,
            (
                "Modified after recording",
                "business-1",
                "investigation-1",
                "evidence-1",
            ),
        )

    assert repository.verify_integrity(
        "business-1", "investigation-1", "evidence-1"
    ) is False
