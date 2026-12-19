import pytest

from app.inventio.domain import (
    EvidenceRecord,
    EvidenceType,
    Hypothesis,
    InvestigationBudget,
    InvestigationMode,
    InvestigationState,
    ProblemDefinition,
    VerificationLevel,
    can_transition,
)


def test_investigation_state_machine_rejects_skipping_verification():
    assert can_transition(InvestigationState.INTAKE, InvestigationState.FORMALISE)
    assert not can_transition(InvestigationState.INTAKE, InvestigationState.DELIVER)
    assert not can_transition(InvestigationState.DELIVER, InvestigationState.INTAKE)


def test_terminal_states_cannot_transition():
    for state in (
        InvestigationState.DELIVER,
        InvestigationState.UNRESOLVED,
        InvestigationState.CANCELLED,
        InvestigationState.FAILED,
    ):
        assert not can_transition(state, InvestigationState.FORMALISE)


def test_budget_tracks_consumption():
    budget = InvestigationBudget(7200, 5000, 100000)
    used = budget.consume(time_seconds=30, cost_minor=125, tokens=900)
    assert used.remaining_time_seconds == 7170
    assert used.remaining_cost_minor == 4875
    assert used.remaining_tokens == 99100


def test_budget_refuses_overconsumption():
    budget = InvestigationBudget(60, 100, 1000)
    with pytest.raises(ValueError, match="exceeds"):
        budget.consume(cost_minor=101)


def test_budget_rejects_boolean_as_integer():
    with pytest.raises(TypeError):
        InvestigationBudget(True, 100, 1000)


def test_problem_requires_success_criteria():
    with pytest.raises(ValueError, match="success criterion"):
        ProblemDefinition(
            objective="Solve the problem",
            current_state="Unknown",
            constraints=(),
            success_criteria=(),
            failure_criteria=(),
            verification_required=True,
            mode=InvestigationMode.KNOWLEDGE,
        )


def test_hypothesis_scores_must_be_bounded():
    with pytest.raises(ValueError, match="between 0 and 1"):
        Hypothesis(
            hypothesis_id="h-1",
            statement="A testable idea",
            rationale="Evidence suggests this",
            estimated_cost_minor=0,
            risk_score=1.2,
            testability_score=0.8,
            proposed_test="Run a controlled test",
        )


def test_simulation_cannot_claim_real_world_verification():
    with pytest.raises(ValueError, match="physical-test evidence"):
        EvidenceRecord(
            evidence_id="e-1",
            business_id="tenant-1",
            investigation_id="inv-1",
            evidence_type=EvidenceType.SIMULATION,
            source="simulation-runner",
            description="Simulated outcome",
            content_sha256="a" * 64,
            verification_level=VerificationLevel.VERIFIED_IN_REAL_WORLD,
            independently_verified=True,
        )


def test_real_world_verification_requires_independent_verifier():
    with pytest.raises(ValueError, match="independent verification"):
        EvidenceRecord(
            evidence_id="e-2",
            business_id="tenant-1",
            investigation_id="inv-1",
            evidence_type=EvidenceType.PHYSICAL_TEST,
            source="owner-upload",
            description="Physical test result",
            content_sha256="b" * 64,
            verification_level=VerificationLevel.VERIFIED_IN_REAL_WORLD,
            independently_verified=False,
        )


def test_simulation_evidence_has_explicit_ceiling():
    evidence = EvidenceRecord(
        evidence_id="e-3",
        business_id="tenant-1",
        investigation_id="inv-1",
        evidence_type=EvidenceType.SIMULATION,
        source="sandbox",
        description="Simulation result",
        content_sha256="c" * 64,
        verification_level=VerificationLevel.VERIFIED_IN_SIMULATION,
    )
    assert evidence.verification_level == VerificationLevel.VERIFIED_IN_SIMULATION
