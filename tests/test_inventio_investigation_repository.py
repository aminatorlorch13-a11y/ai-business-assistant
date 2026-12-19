import sqlite3

import pytest

from app.inventio.domain import (
    Hypothesis,
    InvestigationBudget,
    InvestigationMode,
    InvestigationState,
    InvestigationVerdict,
    ProblemDefinition,
)
from app.inventio.investigation_repository import (
    SQLiteInventioInvestigationRepository,
)
from app.persistence.database import SQLiteDatabase


def make_database(tmp_path):
    database = SQLiteDatabase(tmp_path / "investigation.sqlite3")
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


def make_problem():
    return ProblemDefinition(
        objective="Improve business operations",
        current_state="Manual processes",
        constraints=("Limited budget",),
        success_criteria=("Verified improvement",),
        failure_criteria=("No measurable improvement",),
        verification_required=True,
        mode=InvestigationMode.DESIGN,
    )


def make_budget():
    return InvestigationBudget(
        max_time_seconds=3600,
        max_cost_minor=10000,
        max_tokens=50000,
    )


def make_hypothesis():
    return Hypothesis(
        hypothesis_id="hypothesis-1",
        statement="Automation can reduce processing time.",
        rationale="Repeated manual work consumes time.",
        estimated_cost_minor=100,
        risk_score=0.2,
        testability_score=0.9,
        proposed_test="Compare measured processing times.",
    )


def make_repository(tmp_path):
    return SQLiteInventioInvestigationRepository(make_database(tmp_path))


def create_investigation(repository, **overrides):
    values = {
        "business_id": "business-1",
        "investigation_id": "investigation-1",
        "title": "Operations investigation",
        "problem": make_problem(),
        "budget": make_budget(),
    }
    values.update(overrides)
    return repository.create(**values)


def test_create_persists_investigation_and_initial_history(tmp_path):
    repository = make_repository(tmp_path)

    created = create_investigation(repository)

    assert created["state"] is InvestigationState.INTAKE
    assert created["verdict"] is InvestigationVerdict.IN_PROGRESS
    assert created["revision"] == 1
    assert created["problem"] == make_problem()
    assert created["budget"] == make_budget()

    history = repository.history("business-1", "investigation-1")
    assert len(history) == 1
    assert history[0]["reason"] == "Investigation created"


def test_investigations_are_scoped_to_business(tmp_path):
    repository = make_repository(tmp_path)
    create_investigation(repository)

    assert repository.get("business-2", "investigation-1") is None
    assert repository.list_for_business("business-2") == []
    assert len(repository.list_for_business("business-1")) == 1


def test_unknown_business_is_rejected(tmp_path):
    repository = make_repository(tmp_path)

    with pytest.raises(ValueError, match="business_id"):
        create_investigation(repository, business_id="missing-business")


def test_duplicate_investigation_is_rejected(tmp_path):
    repository = make_repository(tmp_path)
    create_investigation(repository)

    with pytest.raises(sqlite3.IntegrityError):
        create_investigation(repository)


def test_valid_transition_records_history(tmp_path):
    repository = make_repository(tmp_path)
    create_investigation(repository)

    updated = repository.transition(
        "business-1",
        "investigation-1",
        InvestigationState.FORMALISE,
        "Problem statement reviewed",
        expected_revision=1,
    )

    assert updated["state"] is InvestigationState.FORMALISE
    assert updated["revision"] == 2

    history = repository.history("business-1", "investigation-1")
    assert len(history) == 2
    assert history[1]["previous_state"] == "intake"
    assert history[1]["new_state"] == "formalise"


def test_invalid_transition_is_rejected(tmp_path):
    repository = make_repository(tmp_path)
    create_investigation(repository)

    with pytest.raises(ValueError, match="Invalid investigation transition"):
        repository.transition(
            "business-1",
            "investigation-1",
            InvestigationState.DELIVER,
            "Skip required stages",
        )


def test_revision_conflict_is_rejected(tmp_path):
    repository = make_repository(tmp_path)
    create_investigation(repository)

    with pytest.raises(ValueError, match="revision conflict"):
        repository.transition(
            "business-1",
            "investigation-1",
            InvestigationState.FORMALISE,
            "Stale update",
            expected_revision=99,
        )


def test_budget_consumption_persists(tmp_path):
    repository = make_repository(tmp_path)
    create_investigation(repository)

    updated = repository.consume_budget(
        "business-1",
        "investigation-1",
        time_seconds=60,
        cost_minor=250,
        tokens=500,
    )

    assert updated["budget"].spent_time_seconds == 60
    assert updated["budget"].spent_cost_minor == 250
    assert updated["budget"].spent_tokens == 500


def test_budget_cannot_exceed_authorised_limits(tmp_path):
    repository = make_repository(tmp_path)
    create_investigation(repository)

    with pytest.raises(ValueError, match="exceeds"):
        repository.consume_budget(
            "business-1",
            "investigation-1",
            time_seconds=3601,
        )

    unchanged = repository.get("business-1", "investigation-1")
    assert unchanged["budget"] == make_budget()


def test_hypothesis_can_be_added_and_listed(tmp_path):
    repository = make_repository(tmp_path)
    create_investigation(repository)

    hypothesis = make_hypothesis()
    repository.add_hypothesis(
        "business-1", "investigation-1", hypothesis
    )

    assert repository.list_hypotheses(
        "business-1", "investigation-1"
    ) == [hypothesis]


def test_hypothesis_cannot_be_added_after_hypothesis_stage(tmp_path):
    repository = make_repository(tmp_path)
    create_investigation(repository)

    repository.transition(
        "business-1",
        "investigation-1",
        InvestigationState.FORMALISE,
        "Formalisation complete",
    )
    repository.transition(
        "business-1",
        "investigation-1",
        InvestigationState.HYPOTHESISE,
        "Hypothesis stage opened",
    )
    repository.transition(
        "business-1",
        "investigation-1",
        InvestigationState.SIMULATE,
        "Simulation started",
    )

    with pytest.raises(ValueError, match="current state"):
        repository.add_hypothesis(
            "business-1", "investigation-1", make_hypothesis()
        )


def test_hypotheses_are_immutable(tmp_path):
    database = make_database(tmp_path)
    repository = SQLiteInventioInvestigationRepository(database)
    create_investigation(repository)
    repository.add_hypothesis(
        "business-1", "investigation-1", make_hypothesis()
    )

    with pytest.raises(sqlite3.IntegrityError):
        with database.transaction() as connection:
            connection.execute(
                """
                UPDATE inventio_hypotheses
                SET statement = 'Tampered'
                WHERE hypothesis_id = 'hypothesis-1'
                """
            )

    with pytest.raises(sqlite3.IntegrityError):
        with database.transaction() as connection:
            connection.execute(
                """
                DELETE FROM inventio_hypotheses
                WHERE hypothesis_id = 'hypothesis-1'
                """
            )


def test_investigation_history_is_immutable(tmp_path):
    database = make_database(tmp_path)
    repository = SQLiteInventioInvestigationRepository(database)
    create_investigation(repository)

    with pytest.raises(sqlite3.IntegrityError):
        with database.transaction() as connection:
            connection.execute(
                """
                UPDATE inventio_investigation_history
                SET reason = 'Tampered'
                """
            )

    with pytest.raises(sqlite3.IntegrityError):
        with database.transaction() as connection:
            connection.execute("DELETE FROM inventio_investigation_history")


def test_budget_consumption_creates_a_matching_history_revision(tmp_path):
    repository = make_repository(tmp_path)
    create_investigation(repository)

    updated = repository.consume_budget(
        "business-1",
        "investigation-1",
        time_seconds=30,
        tokens=100,
    )

    history = repository.history("business-1", "investigation-1")

    assert updated["revision"] == 2
    assert [entry["revision"] for entry in history] == [1, 2]
    assert history[1]["previous_state"] == history[1]["new_state"]
    assert "time_seconds=30" in history[1]["reason"]
    assert "tokens=100" in history[1]["reason"]


def test_proven_verdict_requires_trusted_verification(tmp_path):
    repository = make_repository(tmp_path)
    create_investigation(repository)

    with pytest.raises(ValueError, match="trusted independent verification"):
        repository.transition(
            "business-1",
            "investigation-1",
            InvestigationState.FORMALISE,
            "Attempt to claim proof",
            verdict=InvestigationVerdict.PROVEN,
        )

    unchanged = repository.get("business-1", "investigation-1")
    assert unchanged["revision"] == 1
    assert unchanged["verdict"] is InvestigationVerdict.IN_PROGRESS
