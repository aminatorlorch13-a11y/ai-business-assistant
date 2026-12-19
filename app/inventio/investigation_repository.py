from __future__ import annotations

import json
import uuid
from dataclasses import asdict
from datetime import datetime, timezone

from app.inventio.domain import (
    Hypothesis,
    InvestigationBudget,
    InvestigationMode,
    InvestigationState,
    InvestigationVerdict,
    ProblemDefinition,
    can_transition,
)
from app.persistence.database import SQLiteDatabase


class SQLiteInventioInvestigationRepository:
    """Tenant-scoped persistent INVENTIO investigation lifecycle."""

    def __init__(self, database: SQLiteDatabase) -> None:
        if not isinstance(database, SQLiteDatabase):
            raise TypeError("database must be a SQLiteDatabase.")
        self._database = database

    @staticmethod
    def _scope(business_id: str, investigation_id: str) -> None:
        for name, value in (
            ("business_id", business_id),
            ("investigation_id", investigation_id),
        ):
            if not isinstance(value, str):
                raise TypeError(f"{name} must be a string.")
            if not value.strip():
                raise ValueError(f"{name} cannot be empty.")

    @staticmethod
    def _problem_json(problem: ProblemDefinition) -> str:
        return json.dumps({
            "objective": problem.objective,
            "current_state": problem.current_state,
            "constraints": list(problem.constraints),
            "success_criteria": list(problem.success_criteria),
            "failure_criteria": list(problem.failure_criteria),
            "verification_required": problem.verification_required,
            "mode": problem.mode.value,
        }, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    @staticmethod
    def _budget_json(budget: InvestigationBudget) -> str:
        return json.dumps(asdict(budget), sort_keys=True, separators=(",", ":"))

    @staticmethod
    def _decode(row):
        if row is None:
            return None
        return {
            "investigation_id": row["investigation_id"],
            "business_id": row["business_id"],
            "title": row["title"],
            "mode": InvestigationMode(row["mode"]),
            "state": InvestigationState(row["state"]),
            "verdict": InvestigationVerdict(row["verdict"]),
            "problem": ProblemDefinition(**{
                **json.loads(row["problem_json"]),
                "constraints": tuple(json.loads(row["problem_json"])["constraints"]),
                "success_criteria": tuple(json.loads(row["problem_json"])["success_criteria"]),
                "failure_criteria": tuple(json.loads(row["problem_json"])["failure_criteria"]),
                "mode": InvestigationMode(json.loads(row["problem_json"])["mode"]),
            }),
            "budget": InvestigationBudget(**json.loads(row["budget_json"])),
            "revision": row["revision"],
            "created_at": datetime.fromisoformat(row["created_at"]),
            "updated_at": datetime.fromisoformat(row["updated_at"]),
        }

    def create(
        self,
        business_id: str,
        investigation_id: str,
        title: str,
        problem: ProblemDefinition,
        budget: InvestigationBudget,
    ) -> dict:
        self._scope(business_id, investigation_id)
        if not isinstance(title, str) or not title.strip():
            raise ValueError("title cannot be empty.")
        if not isinstance(problem, ProblemDefinition):
            raise TypeError("problem must be a ProblemDefinition.")
        if not isinstance(budget, InvestigationBudget):
            raise TypeError("budget must be an InvestigationBudget.")

        now = datetime.now(timezone.utc).isoformat()
        with self._database.transaction() as connection:
            if connection.execute(
                "SELECT 1 FROM businesses WHERE business_id = ?",
                (business_id,),
            ).fetchone() is None:
                raise ValueError("business_id does not reference an existing business.")

            connection.execute("""
                INSERT INTO inventio_investigations (
                    investigation_id, business_id, title, mode, state,
                    verdict, problem_json, budget_json, revision,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """, (
                investigation_id, business_id, title.strip(),
                problem.mode.value, InvestigationState.INTAKE.value,
                InvestigationVerdict.IN_PROGRESS.value,
                self._problem_json(problem), self._budget_json(budget),
                now, now,
            ))
            connection.execute("""
                INSERT INTO inventio_investigation_history (
                    history_id, business_id, investigation_id, revision,
                    previous_state, new_state, previous_verdict,
                    new_verdict, reason, recorded_at
                ) VALUES (?, ?, ?, 1, NULL, ?, NULL, ?, ?, ?)
            """, (
                str(uuid.uuid4()), business_id, investigation_id,
                InvestigationState.INTAKE.value,
                InvestigationVerdict.IN_PROGRESS.value,
                "Investigation created", now,
            ))

        return self.get(business_id, investigation_id)

    def get(self, business_id: str, investigation_id: str) -> dict | None:
        self._scope(business_id, investigation_id)
        with self._database.connection() as connection:
            row = connection.execute("""
                SELECT * FROM inventio_investigations
                WHERE business_id = ? AND investigation_id = ?
            """, (business_id, investigation_id)).fetchone()
        return self._decode(row)

    def list_for_business(self, business_id: str) -> list[dict]:
        if not isinstance(business_id, str) or not business_id.strip():
            raise ValueError("business_id cannot be empty.")
        with self._database.connection() as connection:
            rows = connection.execute("""
                SELECT * FROM inventio_investigations
                WHERE business_id = ?
                ORDER BY updated_at DESC, investigation_id
            """, (business_id,)).fetchall()
        return [self._decode(row) for row in rows]

    def transition(
        self,
        business_id: str,
        investigation_id: str,
        target: InvestigationState,
        reason: str,
        *,
        verdict: InvestigationVerdict | None = None,
        expected_revision: int | None = None,
    ) -> dict:
        self._scope(business_id, investigation_id)
        if not isinstance(target, InvestigationState):
            raise TypeError("target must be an InvestigationState.")
        if verdict is not None and not isinstance(verdict, InvestigationVerdict):
            raise TypeError("verdict must be an InvestigationVerdict or None.")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("reason cannot be empty.")

        now = datetime.now(timezone.utc).isoformat()
        with self._database.transaction() as connection:
            row = connection.execute("""
                SELECT state, verdict, revision
                FROM inventio_investigations
                WHERE business_id = ? AND investigation_id = ?
            """, (business_id, investigation_id)).fetchone()

            if row is None:
                raise ValueError("Investigation not found.")

            current = InvestigationState(row["state"])
            if expected_revision is not None and row["revision"] != expected_revision:
                raise ValueError("Investigation revision conflict.")
            if not can_transition(current, target):
                raise ValueError(f"Invalid investigation transition: {current.value} -> {target.value}.")

            previous_verdict = InvestigationVerdict(row["verdict"])
            new_verdict = verdict or previous_verdict
            if new_verdict is InvestigationVerdict.PROVEN:
                raise ValueError(
                    "PROVEN requires trusted independent verification."
                )
            revision = row["revision"] + 1

            connection.execute("""
                UPDATE inventio_investigations
                SET state = ?, verdict = ?, revision = ?, updated_at = ?
                WHERE business_id = ? AND investigation_id = ?
            """, (
                target.value, new_verdict.value, revision, now,
                business_id, investigation_id,
            ))

            connection.execute("""
                INSERT INTO inventio_investigation_history (
                    history_id, business_id, investigation_id, revision,
                    previous_state, new_state, previous_verdict,
                    new_verdict, reason, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                str(uuid.uuid4()), business_id, investigation_id,
                revision, current.value, target.value,
                previous_verdict.value, new_verdict.value,
                reason.strip(), now,
            ))

        return self.get(business_id, investigation_id)

    def consume_budget(
        self,
        business_id: str,
        investigation_id: str,
        *,
        time_seconds: int = 0,
        cost_minor: int = 0,
        tokens: int = 0,
    ) -> dict:
        self._scope(business_id, investigation_id)
        now = datetime.now(timezone.utc).isoformat()

        with self._database.transaction() as connection:
            row = connection.execute(
                """
                SELECT budget_json, state, verdict, revision
                FROM inventio_investigations
                WHERE business_id = ? AND investigation_id = ?
                """,
                (business_id, investigation_id),
            ).fetchone()

            if row is None:
                raise ValueError("Investigation not found.")

            budget = InvestigationBudget(**json.loads(row["budget_json"]))
            updated = budget.consume(
                time_seconds=time_seconds,
                cost_minor=cost_minor,
                tokens=tokens,
            )

            revision = row["revision"] + 1
            state = InvestigationState(row["state"])
            verdict = InvestigationVerdict(row["verdict"])

            connection.execute(
                """
                UPDATE inventio_investigations
                SET budget_json = ?, revision = ?, updated_at = ?
                WHERE business_id = ? AND investigation_id = ?
                """,
                (
                    self._budget_json(updated),
                    revision,
                    now,
                    business_id,
                    investigation_id,
                ),
            )

            connection.execute(
                """
                INSERT INTO inventio_investigation_history (
                    history_id, business_id, investigation_id, revision,
                    previous_state, new_state, previous_verdict,
                    new_verdict, reason, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    business_id,
                    investigation_id,
                    revision,
                    state.value,
                    state.value,
                    verdict.value,
                    verdict.value,
                    (
                        "Budget usage recorded: "
                        f"time_seconds={time_seconds}, "
                        f"cost_minor={cost_minor}, tokens={tokens}"
                    ),
                    now,
                ),
            )

        return self.get(business_id, investigation_id)

    def add_hypothesis(
        self,
        business_id: str,
        investigation_id: str,
        hypothesis: Hypothesis,
    ) -> Hypothesis:
        self._scope(business_id, investigation_id)
        if not isinstance(hypothesis, Hypothesis):
            raise TypeError("hypothesis must be a Hypothesis.")

        with self._database.transaction() as connection:
            investigation = connection.execute("""
                SELECT state FROM inventio_investigations
                WHERE business_id = ? AND investigation_id = ?
            """, (business_id, investigation_id)).fetchone()

            if investigation is None:
                raise ValueError("Investigation not found.")
            if InvestigationState(investigation["state"]) not in {
                InvestigationState.HYPOTHESISE,
                InvestigationState.INTAKE,
                InvestigationState.FORMALISE,
            }:
                raise ValueError("Hypotheses cannot be added in the current state.")

            connection.execute("""
                INSERT INTO inventio_hypotheses (
                    hypothesis_id, business_id, investigation_id,
                    statement, rationale, estimated_cost_minor,
                    risk_score, testability_score, proposed_test,
                    status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'proposed', ?)
            """, (
                hypothesis.hypothesis_id, business_id, investigation_id,
                hypothesis.statement, hypothesis.rationale,
                hypothesis.estimated_cost_minor, hypothesis.risk_score,
                hypothesis.testability_score, hypothesis.proposed_test,
                datetime.now(timezone.utc).isoformat(),
            ))

        return hypothesis

    def list_hypotheses(
        self, business_id: str, investigation_id: str
    ) -> list[Hypothesis]:
        self._scope(business_id, investigation_id)
        with self._database.connection() as connection:
            rows = connection.execute("""
                SELECT * FROM inventio_hypotheses
                WHERE business_id = ? AND investigation_id = ?
                ORDER BY created_at, hypothesis_id
            """, (business_id, investigation_id)).fetchall()

        return [
            Hypothesis(
                hypothesis_id=row["hypothesis_id"],
                statement=row["statement"],
                rationale=row["rationale"],
                estimated_cost_minor=row["estimated_cost_minor"],
                risk_score=row["risk_score"],
                testability_score=row["testability_score"],
                proposed_test=row["proposed_test"],
            )
            for row in rows
        ]

    def history(self, business_id: str, investigation_id: str) -> list[dict]:
        self._scope(business_id, investigation_id)
        with self._database.connection() as connection:
            rows = connection.execute("""
                SELECT * FROM inventio_investigation_history
                WHERE business_id = ? AND investigation_id = ?
                ORDER BY revision
            """, (business_id, investigation_id)).fetchall()
        return [dict(row) for row in rows]
