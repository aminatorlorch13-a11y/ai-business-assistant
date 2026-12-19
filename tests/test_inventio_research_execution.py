from app.assistant.capability import Capability
from app.assistant.execution import CapabilityExecutionRequest
from app.assistant.inventio_capability_handlers import InventioCapabilityHandlers
from app.inventio.domain import (
    InvestigationBudget,
    InvestigationMode,
    InvestigationState,
    ProblemDefinition,
    VerificationLevel,
)
from app.inventio.evidence_repository import SQLiteInventioEvidenceRepository
from app.inventio.investigation_repository import (
    SQLiteInventioInvestigationRepository,
)
from app.persistence.business_repository import SQLiteBusinessRepository
from app.persistence.database import SQLiteDatabase
from app.research.free_search_providers import (
    DuckDuckGoResearchProvider,
    GDELTResearchProvider,
    HackerNewsResearchProvider,
    WikipediaResearchProvider,
)
from app.research.multi_source_provider import MultiSourceResearchProvider


def test_real_research_persists_untrusted_evidence_and_consumes_budget(tmp_path):
    database = SQLiteDatabase(tmp_path / "real_research.sqlite3")
    database.initialize()

    with database.transaction() as connection:
        connection.execute(
            """
            INSERT INTO businesses (
                business_id, name, owner_name, assistant_name, assistant_voice
            ) VALUES (?, ?, ?, ?, ?)
            """,
            ("business-1", "Test Business", "Owner", "Assistant", "female"),
        )

    investigations = SQLiteInventioInvestigationRepository(database)
    evidence = SQLiteInventioEvidenceRepository(database)
    businesses = SQLiteBusinessRepository(database)

    investigations.create(
        business_id="business-1",
        investigation_id="investigation-1",
        title="South Africa research",
        problem=ProblemDefinition(
            objective="Understand South African population statistics",
            current_state="Information not yet collected",
            constraints=("Use public sources",),
            success_criteria=("Collect relevant research sources",),
            failure_criteria=("No usable research returned",),
            verification_required=True,
            mode=InvestigationMode.DESIGN,
        ),
        budget=InvestigationBudget(
            max_time_seconds=3600,
            max_cost_minor=10000,
            max_tokens=50000,
        ),
    )
    investigations.transition(
        "business-1",
        "investigation-1",
        InvestigationState.FORMALISE,
        "Research scope approved",
        expected_revision=1,
    )

    provider = MultiSourceResearchProvider([
        DuckDuckGoResearchProvider(),
        WikipediaResearchProvider(),
        GDELTResearchProvider(),
        HackerNewsResearchProvider(),
    ])

    handler = InventioCapabilityHandlers(
        evidence_repository=evidence,
        investigation_repository=investigations,
        business_repository=businesses,
        research_provider=provider,
    )

    request = CapabilityExecutionRequest(
        capability=Capability.INVENTIO,
        operation="research",
        business_id="business-1",
        arguments={
            "investigation_id": "investigation-1",
            "query": "South Africa population statistics",
        },
        reason="Collect public research for the investigation",
        actor_user_id="owner-1",
    )

    result = handler.research(request)

    assert result.success is True
    assert result.data["summary"]
    assert result.data["evidence_id"]
    assert result.data["content_trust"] == "untrusted_external_research"
    assert result.data["verification_level"] == (
        VerificationLevel.RESEARCH_SUPPORTED.value
    )
    assert result.data["independently_verified"] is False

    stored = evidence.get(
        "business-1",
        "investigation-1",
        result.data["evidence_id"],
    )
    assert stored is not None
    assert stored.verification_level is VerificationLevel.RESEARCH_SUPPORTED
    assert stored.independently_verified is False
    assert evidence.verify_integrity(
        "business-1",
        "investigation-1",
        result.data["evidence_id"],
    )

    updated = investigations.get("business-1", "investigation-1")
    assert updated["budget"].spent_time_seconds >= 1
    assert result.data["usage"]["time_seconds"] >= 1
    assert result.data["usage"]["cost_metered"] is False
    assert result.data["usage"]["tokens_metered"] is False
