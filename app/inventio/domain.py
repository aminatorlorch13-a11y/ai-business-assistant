from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
import math
from typing import Mapping


class InvestigationMode(str, Enum):
    CODE = "code"
    DESIGN = "design"
    KNOWLEDGE = "knowledge"


class InvestigationState(str, Enum):
    INTAKE = "intake"
    FORMALISE = "formalise"
    HYPOTHESISE = "hypothesise"
    SIMULATE = "simulate"
    PROTOTYPE = "prototype"
    VERIFY = "verify"
    REAL_WORLD_GATE = "real_world_gate"
    DELIVER = "deliver"
    UNRESOLVED = "unresolved"
    CANCELLED = "cancelled"
    FAILED = "failed"


class VerificationLevel(str, Enum):
    NONE = "none"
    RESEARCH_SUPPORTED = "research_supported"
    VERIFIED_IN_SIMULATION = "verified_in_simulation"
    VERIFIED_IN_CODE = "verified_in_code"
    VERIFIED_IN_LAB = "verified_in_lab"
    VERIFIED_IN_REAL_WORLD = "verified_in_real_world"


class InvestigationVerdict(str, Enum):
    IN_PROGRESS = "in_progress"
    PROVEN = "proven"
    UNPROVEN = "unproven"
    REFUTED = "refuted"
    NEEDS_PHYSICAL_TESTING = "needs_physical_testing"
    UNRESOLVED = "unresolved"


class EvidenceType(str, Enum):
    SOURCE = "source"
    OBSERVATION = "observation"
    SIMULATION = "simulation"
    TEST_RESULT = "test_result"
    LAB_RESULT = "lab_result"
    PHYSICAL_TEST = "physical_test"
    ARTIFACT = "artifact"


_TRANSITIONS = {
    InvestigationState.INTAKE: {
        InvestigationState.FORMALISE,
        InvestigationState.CANCELLED,
        InvestigationState.FAILED,
    },
    InvestigationState.FORMALISE: {
        InvestigationState.HYPOTHESISE,
        InvestigationState.UNRESOLVED,
        InvestigationState.CANCELLED,
        InvestigationState.FAILED,
    },
    InvestigationState.HYPOTHESISE: {
        InvestigationState.SIMULATE,
        InvestigationState.UNRESOLVED,
        InvestigationState.CANCELLED,
        InvestigationState.FAILED,
    },
    InvestigationState.SIMULATE: {
        InvestigationState.PROTOTYPE,
        InvestigationState.UNRESOLVED,
        InvestigationState.CANCELLED,
        InvestigationState.FAILED,
    },
    InvestigationState.PROTOTYPE: {
        InvestigationState.VERIFY,
        InvestigationState.UNRESOLVED,
        InvestigationState.CANCELLED,
        InvestigationState.FAILED,
    },
    InvestigationState.VERIFY: {
        InvestigationState.REAL_WORLD_GATE,
        InvestigationState.DELIVER,
        InvestigationState.UNRESOLVED,
        InvestigationState.CANCELLED,
        InvestigationState.FAILED,
    },
    InvestigationState.REAL_WORLD_GATE: {
        InvestigationState.DELIVER,
        InvestigationState.UNRESOLVED,
        InvestigationState.CANCELLED,
        InvestigationState.FAILED,
    },
    InvestigationState.DELIVER: set(),
    InvestigationState.UNRESOLVED: set(),
    InvestigationState.CANCELLED: set(),
    InvestigationState.FAILED: set(),
}


def can_transition(
    current: InvestigationState,
    target: InvestigationState,
) -> bool:
    if not isinstance(current, InvestigationState):
        raise TypeError("current must be an InvestigationState.")
    if not isinstance(target, InvestigationState):
        raise TypeError("target must be an InvestigationState.")
    return target in _TRANSITIONS[current]


@dataclass(frozen=True)
class InvestigationBudget:
    max_time_seconds: int
    max_cost_minor: int
    max_tokens: int
    spent_time_seconds: int = 0
    spent_cost_minor: int = 0
    spent_tokens: int = 0

    def __post_init__(self) -> None:
        values = (
            self.max_time_seconds,
            self.max_cost_minor,
            self.max_tokens,
            self.spent_time_seconds,
            self.spent_cost_minor,
            self.spent_tokens,
        )
        if any(not isinstance(value, int) or isinstance(value, bool) for value in values):
            raise TypeError("Budget values must be integers.")
        if any(value < 0 for value in values):
            raise ValueError("Budget values cannot be negative.")
        if self.max_time_seconds == 0 or self.max_tokens == 0:
            raise ValueError("Time and token budgets must be greater than zero.")
        if self.spent_time_seconds > self.max_time_seconds:
            raise ValueError("Spent time exceeds the authorised budget.")
        if self.spent_cost_minor > self.max_cost_minor:
            raise ValueError("Spent cost exceeds the authorised budget.")
        if self.spent_tokens > self.max_tokens:
            raise ValueError("Spent tokens exceed the authorised budget.")

    @property
    def remaining_time_seconds(self) -> int:
        return self.max_time_seconds - self.spent_time_seconds

    @property
    def remaining_cost_minor(self) -> int:
        return self.max_cost_minor - self.spent_cost_minor

    @property
    def remaining_tokens(self) -> int:
        return self.max_tokens - self.spent_tokens

    @property
    def exhausted(self) -> bool:
        return (
            self.remaining_time_seconds == 0
            or self.remaining_cost_minor == 0
            or self.remaining_tokens == 0
        )

    def consume(
        self,
        *,
        time_seconds: int = 0,
        cost_minor: int = 0,
        tokens: int = 0,
    ) -> InvestigationBudget:
        increments = (time_seconds, cost_minor, tokens)
        if any(not isinstance(value, int) or isinstance(value, bool) for value in increments):
            raise TypeError("Consumption values must be integers.")
        if any(value < 0 for value in increments):
            raise ValueError("Consumption values cannot be negative.")
        return InvestigationBudget(
            max_time_seconds=self.max_time_seconds,
            max_cost_minor=self.max_cost_minor,
            max_tokens=self.max_tokens,
            spent_time_seconds=self.spent_time_seconds + time_seconds,
            spent_cost_minor=self.spent_cost_minor + cost_minor,
            spent_tokens=self.spent_tokens + tokens,
        )


@dataclass(frozen=True)
class ProblemDefinition:
    objective: str
    current_state: str
    constraints: tuple[str, ...]
    success_criteria: tuple[str, ...]
    failure_criteria: tuple[str, ...]
    verification_required: bool
    mode: InvestigationMode

    def __post_init__(self) -> None:
        for name in ("objective", "current_state"):
            value = getattr(self, name)
            if not isinstance(value, str):
                raise TypeError(f"{name} must be a string.")
            if not value.strip():
                raise ValueError(f"{name} cannot be empty.")
        for name in ("constraints", "success_criteria", "failure_criteria"):
            values = getattr(self, name)
            if not isinstance(values, tuple):
                raise TypeError(f"{name} must be a tuple.")
            if any(not isinstance(item, str) or not item.strip() for item in values):
                raise ValueError(f"{name} must contain non-empty strings.")
        if not self.success_criteria:
            raise ValueError("At least one success criterion is required.")
        if not isinstance(self.verification_required, bool):
            raise TypeError("verification_required must be a boolean.")
        if not isinstance(self.mode, InvestigationMode):
            raise TypeError("mode must be an InvestigationMode.")


@dataclass(frozen=True)
class Hypothesis:
    hypothesis_id: str
    statement: str
    rationale: str
    estimated_cost_minor: int
    risk_score: float
    testability_score: float
    proposed_test: str

    def __post_init__(self) -> None:
        for name in ("hypothesis_id", "statement", "rationale", "proposed_test"):
            value = getattr(self, name)
            if not isinstance(value, str):
                raise TypeError(f"{name} must be a string.")
            if not value.strip():
                raise ValueError(f"{name} cannot be empty.")
        if (
            not isinstance(self.estimated_cost_minor, int)
            or isinstance(self.estimated_cost_minor, bool)
        ):
            raise TypeError("estimated_cost_minor must be an integer.")
        if self.estimated_cost_minor < 0:
            raise ValueError("estimated_cost_minor cannot be negative.")
        for name in ("risk_score", "testability_score"):
            value = getattr(self, name)
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise TypeError(f"{name} must be numeric.")
            if not math.isfinite(value) or not 0 <= value <= 1:
                raise ValueError(f"{name} must be between 0 and 1.")


@dataclass(frozen=True)
class EvidenceRecord:
    evidence_id: str
    business_id: str
    investigation_id: str
    evidence_type: EvidenceType
    source: str
    description: str
    content_sha256: str
    verification_level: VerificationLevel
    independently_verified: bool = False
    metadata: Mapping[str, str] | None = None
    version: int = 1
    recorded_at: datetime | None = field(default=None, compare=False)
    integrity_sha256: str | None = None
    previous_integrity_sha256: str | None = None

    def __post_init__(self) -> None:
        for name in (
            "evidence_id",
            "business_id",
            "investigation_id",
            "source",
            "description",
            "content_sha256",
        ):
            value = getattr(self, name)
            if not isinstance(value, str):
                raise TypeError(f"{name} must be a string.")
            if not value.strip():
                raise ValueError(f"{name} cannot be empty.")
        if len(self.content_sha256) != 64 or any(
            char not in "0123456789abcdef"
            for char in self.content_sha256.lower()
        ):
            raise ValueError("content_sha256 must be a 64-character SHA-256 hex digest.")
        if not isinstance(self.evidence_type, EvidenceType):
            raise TypeError("evidence_type must be an EvidenceType.")
        if not isinstance(self.verification_level, VerificationLevel):
            raise TypeError("verification_level must be a VerificationLevel.")
        if not isinstance(self.independently_verified, bool):
            raise TypeError("independently_verified must be a boolean.")
        if not isinstance(self.version, int) or isinstance(self.version, bool):
            raise TypeError("version must be an integer.")
        if self.version < 1:
            raise ValueError("version must be at least 1.")
        for name in ("integrity_sha256", "previous_integrity_sha256"):
            digest = getattr(self, name)
            if digest is not None:
                if not isinstance(digest, str):
                    raise TypeError(f"{name} must be a string or None.")
                if len(digest) != 64 or any(
                    char not in "0123456789abcdef" for char in digest
                ):
                    raise ValueError(f"{name} must be a lowercase SHA-256 hex digest.")
        if self.version == 1 and self.previous_integrity_sha256 is not None:
            raise ValueError("Version 1 evidence cannot have a previous integrity hash.")
        if self.recorded_at is not None:
            if not isinstance(self.recorded_at, datetime):
                raise TypeError("recorded_at must be a datetime or None.")
            if self.recorded_at.tzinfo is None or self.recorded_at.utcoffset() is None:
                raise ValueError("recorded_at must be timezone-aware.")
        if self.metadata is not None:
            if not isinstance(self.metadata, Mapping):
                raise TypeError("metadata must be a mapping or None.")
            if any(
                not isinstance(key, str)
                or not isinstance(value, str)
                for key, value in self.metadata.items()
            ):
                raise TypeError("metadata keys and values must be strings.")
            object.__setattr__(self, "metadata", dict(self.metadata))

        if self.verification_level == VerificationLevel.VERIFIED_IN_REAL_WORLD:
            if self.evidence_type != EvidenceType.PHYSICAL_TEST:
                raise ValueError("Real-world verification requires physical-test evidence.")
            if not self.independently_verified:
                raise ValueError("Real-world evidence requires independent verification.")
        if self.verification_level in {
            VerificationLevel.VERIFIED_IN_CODE,
            VerificationLevel.VERIFIED_IN_LAB,
        } and not self.independently_verified:
            raise ValueError("Code and lab verification require independent verification.")
        if self.verification_level == VerificationLevel.VERIFIED_IN_SIMULATION:
            if self.evidence_type != EvidenceType.SIMULATION:
                raise ValueError("Simulation verification requires simulation evidence.")
