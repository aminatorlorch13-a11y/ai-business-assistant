from __future__ import annotations
from pathlib import Path
import os

from collections.abc import Mapping

from app.assistant.capability import Capability
from app.inventio.evidence_repository import SQLiteInventioEvidenceRepository
from app.inventio.investigation_repository import SQLiteInventioInvestigationRepository
from app.persistence.business_repository import SQLiteBusinessRepository
from app.assistant.research_capability_handlers import ResearchCapabilityHandlers
from app.research.brave_search_provider import BraveSearchResearchProvider
from app.research.free_search_providers import (
    DuckDuckGoResearchProvider,
    WikipediaResearchProvider,
    GDELTResearchProvider,
    HackerNewsResearchProvider,
)
from app.research.multi_source_provider import MultiSourceResearchProvider
from app.assistant.capability_registry import build_capability_router
from app.assistant.app_capability_handlers import AppCapabilityHandlers
from app.assistant.capability_router import CapabilityRouter
from app.forge.job_store import ForgeJobStore
from app.forge.project_repository_store import ForgeProjectRepositoryStore
from app.forge.artifact_store import ForgeArtifactStore
from app.forge.artifact_vault import ForgeArtifactVault
from app.forge.worker import Executor, ForgeWorker
from app.forge.worker_runtime import ForgeWorkerRunner
from app.forge.sentinel_guards import ForgeSentinelAssessmentService
from app.forge.sentinel_reviewers import build_production_sentinel_reviewers
from app.forge.sentinel_store import ForgeSentinelStore
from app.forge.sentinel_coordinator import ForgeSentinelCoordinator
from app.assistant.structured_processor import StructuredAssistantProcessor
from app.forge.brain_candidate_executor import ForgeBrainCandidateExecutor
from app.commercial.entitlement_resolver import ExplicitEntitlementResolver
from app.persistence.capability_entitlement_repository import (
    SQLiteCapabilityEntitlementRepository,
)
from app.identity.models import UserRole
from app.memory.scoped_service import ScopedMemoryService
from app.persistence.memory_repository import SQLiteMemoryRepository
from app.persistence.safety_repository import SQLiteSafetyRepository
from app.owner.repository import SQLiteOwnerLifestyleRepository
from app.safety.enforcement import SafetyEnforcement
from app.trust.capability_executor import CapabilityExecutor
from app.trust.capability_operation_policy import CapabilityOperationPolicy
from app.trust.capability_policy import CapabilityPolicy
from app.trust.capability_role_policy import CapabilityRoleOperationPolicy


class ProductionCapabilityComposition:
    """
    Production composition root for the new capability execution path.

    This object wires together:
      - explicit commercial entitlements,
      - capability authorization,
      - authenticated role authorization,
      - trusted confirmation policy,
      - emergency safety enforcement,
      - concrete capability routing,
      - capability execution.

    It does not replace the legacy AssistantOrchestrator yet.
    """

    def __init__(
        self,
        *,
        entitlement_resolver: ExplicitEntitlementResolver,
        role_policy: CapabilityRoleOperationPolicy,
        operation_policy: CapabilityOperationPolicy,
        router: CapabilityRouter,
        safety_enforcement: SafetyEnforcement,
        memory_service: ScopedMemoryService,
        forge_job_store: ForgeJobStore | None = None,
        forge_project_repository_store: ForgeProjectRepositoryStore | None = None,
        forge_artifact_store: ForgeArtifactStore | None = None,
        forge_artifact_vault: ForgeArtifactVault | None = None,
        forge_sentinel_coordinator: ForgeSentinelCoordinator | None = None,
    ) -> None:
        if not isinstance(
            entitlement_resolver,
            ExplicitEntitlementResolver,
        ):
            raise TypeError(
                "entitlement_resolver must be an "
                "ExplicitEntitlementResolver."
            )

        if not isinstance(
            role_policy,
            CapabilityRoleOperationPolicy,
        ):
            raise TypeError(
                "role_policy must be a CapabilityRoleOperationPolicy."
            )

        if not isinstance(
            operation_policy,
            CapabilityOperationPolicy,
        ):
            raise TypeError(
                "operation_policy must be a CapabilityOperationPolicy."
            )

        if not isinstance(router, CapabilityRouter):
            raise TypeError(
                "router must be a CapabilityRouter."
            )

        if not isinstance(
            safety_enforcement,
            SafetyEnforcement,
        ):
            raise TypeError(
                "safety_enforcement must be a SafetyEnforcement."
            )

        if not isinstance(memory_service, ScopedMemoryService):
            raise TypeError(
                "memory_service must be a ScopedMemoryService."
            )

        self._entitlement_resolver = entitlement_resolver
        self._role_policy = role_policy
        self._operation_policy = operation_policy
        self._router = router
        self._safety_enforcement = safety_enforcement
        self._memory_service = memory_service
        if forge_job_store is not None and not isinstance(forge_job_store, ForgeJobStore):
            raise TypeError('forge_job_store must be a ForgeJobStore or None.')
        self._forge_job_store = forge_job_store
        if (
            forge_project_repository_store is not None
            and not isinstance(
                forge_project_repository_store, ForgeProjectRepositoryStore
            )
        ):
            raise TypeError(
                "forge_project_repository_store must be a "
                "ForgeProjectRepositoryStore or None."
            )
        self._forge_project_repository_store = forge_project_repository_store
        if forge_artifact_store is not None and not isinstance(forge_artifact_store, ForgeArtifactStore):
            raise TypeError('forge_artifact_store must be a ForgeArtifactStore or None.')
        if forge_artifact_vault is not None and not isinstance(forge_artifact_vault, ForgeArtifactVault):
            raise TypeError('forge_artifact_vault must be a ForgeArtifactVault or None.')
        self._forge_artifact_store = forge_artifact_store
        self._forge_artifact_vault = forge_artifact_vault
        if (
            forge_sentinel_coordinator is not None
            and not isinstance(
                forge_sentinel_coordinator, ForgeSentinelCoordinator
            )
        ):
            raise TypeError(
                "forge_sentinel_coordinator must be a ForgeSentinelCoordinator or None."
            )
        self._forge_sentinel_coordinator = forge_sentinel_coordinator

    @property
    def memory_service(self) -> ScopedMemoryService:
        return self._memory_service

    @property
    def forge_job_store(self) -> ForgeJobStore | None:
        return self._forge_job_store

    @property
    def forge_project_repository_store(
        self,
    ) -> ForgeProjectRepositoryStore | None:
        return self._forge_project_repository_store

    @property
    def forge_artifact_store(self) -> ForgeArtifactStore | None:
        return self._forge_artifact_store

    @property
    def forge_artifact_vault(self) -> ForgeArtifactVault | None:
        return self._forge_artifact_vault

    def create_forge_terminal_service(
        self,
        *,
        workspace_root=None,
    ):
        """Create a tenant-scoped virtual terminal service for Forge candidates."""
        if (
            self._forge_job_store is None
            or self._forge_artifact_store is None
            or self._forge_artifact_vault is None
            or self._forge_sentinel_coordinator is None
        ):
            raise RuntimeError(
                "Forge persistence and Sentinel enforcement must be configured."
            )
        from app.forge.terminal_service import ForgeTerminalService

        runner_url = os.environ.get("FORGE_RUNNER_URL", "").strip()
        runner_token = os.environ.get("FORGE_RUNNER_TOKEN", "").strip()
        runner_client = None

        if bool(runner_url) != bool(runner_token):
            raise RuntimeError(
                "Configure both FORGE_RUNNER_URL and FORGE_RUNNER_TOKEN."
            )

        if runner_url and runner_token:
            from app.forge.runner.client import ForgeRunnerClient
            runner_client = ForgeRunnerClient(
                base_url=runner_url,
                token=runner_token,
            )

        return ForgeTerminalService(
            job_store=self._forge_job_store,
            artifact_store=self._forge_artifact_store,
            artifact_vault=self._forge_artifact_vault,
            workspace_root=workspace_root,
            runner_client=runner_client,
            sentinel_coordinator=self._forge_sentinel_coordinator,
        )

    def create_forge_worker(
        self,
        executor: Executor,
        *,
        worker_id: str | None = None,
        lease_seconds: int = 60,
    ) -> ForgeWorker:
        if (
            self._forge_job_store is None
            or self._forge_artifact_vault is None
            or self._forge_sentinel_coordinator is None
        ):
            raise RuntimeError(
                "Forge persistence and Sentinel enforcement must be configured."
            )
        return ForgeWorker(
            job_store=self._forge_job_store,
            executor=executor,
            vault=self._forge_artifact_vault,
            worker_id=worker_id,
            lease_seconds=lease_seconds,
            sentinel_coordinator=self._forge_sentinel_coordinator,
        )

    def create_brain_forge_worker(
        self,
        processor: StructuredAssistantProcessor,
        *,
        worker_id: str | None = None,
        lease_seconds: int = 60,
    ) -> ForgeWorker:
        executor = ForgeBrainCandidateExecutor(processor)
        return self.create_forge_worker(
            executor,
            worker_id=worker_id,
            lease_seconds=lease_seconds,
        )

    def start_brain_forge_worker(
        self,
        processor: StructuredAssistantProcessor,
        *,
        worker_id: str | None = None,
        lease_seconds: int = 60,
        poll_interval: float = 1.0,
    ) -> ForgeWorkerRunner:
        worker = self.create_brain_forge_worker(
            processor,
            worker_id=worker_id,
            lease_seconds=lease_seconds,
        )
        return ForgeWorkerRunner(
            worker,
            poll_interval=poll_interval,
        ).start()

    @property
    def operation_policy(self) -> CapabilityOperationPolicy:
        return self._operation_policy

    @property
    def router(self) -> CapabilityRouter:
        return self._router

    def policy_for_business(
        self,
        business_id: str,
    ) -> CapabilityPolicy:
        entitlements = self._entitlement_resolver.resolve(
            business_id
        )

        return CapabilityPolicy.from_entitlements(
            entitlements
        )

    def executor_for_business(
        self,
        business_id: str,
    ) -> CapabilityExecutor:
        return CapabilityExecutor(
            policy=self.policy_for_business(business_id),
            role_policy=self._role_policy,
            router=self._router,
            safety_enforcement=self._safety_enforcement,
        )


def build_production_capability_composition(
    *,
    database,
    integration_service=None,
    app_action_handler=None,
    weather_context_service=None,
) -> ProductionCapabilityComposition:
    """
    Build the production capability stack.

    Capability grants must be supplied explicitly by the application
    composition layer. No commercial status is converted into grants.
    """

    research_providers = [
        DuckDuckGoResearchProvider(),
        WikipediaResearchProvider(),
        GDELTResearchProvider(),
        HackerNewsResearchProvider(),
    ]

    research_api_key = os.getenv("BRAVE_SEARCH_API_KEY", "").strip()
    if research_api_key:
        research_providers.append(
            BraveSearchResearchProvider(api_key=research_api_key)
        )

    research_handler = ResearchCapabilityHandlers(
        business_repository=SQLiteBusinessRepository(database),
        provider=MultiSourceResearchProvider(research_providers),
    )

    memory_repository = SQLiteMemoryRepository(database)
    memory_service = ScopedMemoryService(memory_repository)

    entitlement_repository = SQLiteCapabilityEntitlementRepository(
        database
    )

    entitlement_resolver = ExplicitEntitlementResolver(
        entitlement_repository
    )

    role_policy = CapabilityRoleOperationPolicy(
        allowed_operations_by_role={
            UserRole.OWNER: {
                Capability.MEMORY: frozenset(
                    {"save", "get", "list", "delete", "set_preferred_form_of_address"}
                ),
                Capability.FORGE: frozenset(
                    {"submit_job", "get_job", "list_jobs"}
                ),
                Capability.INVENTIO: frozenset(
                    {"verify_evidence_integrity", "research"}
                ),
                Capability.COMMUNICATION: frozenset(
                    {"gmail_search", "gmail_read", "gmail_send"}
                ),
                Capability.APP: frozenset({"whatsapp_send_message"}),
                Capability.RESEARCH: frozenset({"search"}),
                Capability.WEATHER: frozenset({"current"}),
            },
            UserRole.ADMIN: {
                Capability.MEMORY: frozenset(
                    {"save", "get", "list", "delete"}
                ),
                Capability.FORGE: frozenset(
                    {"submit_job", "get_job", "list_jobs"}
                ),
                Capability.INVENTIO: frozenset(
                    {"verify_evidence_integrity", "research"}
                ),
                Capability.COMMUNICATION: frozenset(
                    {"gmail_search", "gmail_read", "gmail_send"}
                ),
                Capability.APP: frozenset({"whatsapp_send_message"}),
                Capability.RESEARCH: frozenset({"search"}),
                Capability.WEATHER: frozenset({"current"}),
            },
            UserRole.MEMBER: {
                # Members can use customer-facing business capabilities.
                # Destructive memory actions and owner-profile changes remain
                # restricted to business administrators/owners.
                Capability.MEMORY: frozenset(
                    {"save", "get", "list"}
                ),
                Capability.FORGE: frozenset(
                    {"submit_job", "get_job", "list_jobs"}
                ),
                Capability.INVENTIO: frozenset(
                    {"verify_evidence_integrity", "research"}
                ),
                Capability.COMMUNICATION: frozenset(
                    {"gmail_search", "gmail_read", "gmail_send"}
                ),
                Capability.APP: frozenset({"whatsapp_send_message"}),
                Capability.RESEARCH: frozenset({"search"}),
                Capability.WEATHER: frozenset({"current"}),
            },
        }
    )

    operation_policy = CapabilityOperationPolicy(
        confirmation_by_operation={
            Capability.MEMORY: {
                "save": True,
                "set_preferred_form_of_address": False,
                "get": False,
                "list": False,
                "delete": True,
            },
            Capability.FORGE: {
                "submit_job": True,
                "get_job": False,
                "list_jobs": False,
            },
            Capability.COMMUNICATION: {
                "gmail_search": False,
                "gmail_read": False,
                "gmail_send": True,
            },
            Capability.APP: {
                "whatsapp_send_message": True,
            },
            Capability.RESEARCH: {
                "search": False,
            },
            Capability.WEATHER: {
                "current": False,
            },
            Capability.INVENTIO: {
                "verify_evidence_integrity": False,
                "research": False,
            },
        }
    )

    forge_job_store = ForgeJobStore(database)
    forge_project_repository_store = ForgeProjectRepositoryStore(database)
    artifact_root = Path(
        os.getenv('FORGE_ARTIFACT_STORAGE_PATH', 'data/forge-artifacts')
    ).expanduser()
    forge_artifact_store = ForgeArtifactStore(database, artifact_root)
    forge_artifact_vault = ForgeArtifactVault(forge_artifact_store)

    # Passing Sentinel permits user acceptance only, never production release.
    sentinel_assessment_service = ForgeSentinelAssessmentService(
        reviewers=build_production_sentinel_reviewers()
    )
    forge_sentinel_store = ForgeSentinelStore(database)
    forge_sentinel_coordinator = ForgeSentinelCoordinator(
        artifact_store=forge_artifact_store,
        assessment_service=sentinel_assessment_service,
        sentinel_store=forge_sentinel_store,
    )

    owner_profile_repository = SQLiteOwnerLifestyleRepository(database)

    inventio_evidence_repository = SQLiteInventioEvidenceRepository(database)
    inventio_investigation_repository = SQLiteInventioInvestigationRepository(database)
    inventio_business_repository = SQLiteBusinessRepository(database)
    inventio_research_provider = MultiSourceResearchProvider([
        DuckDuckGoResearchProvider(),
        WikipediaResearchProvider(),
        GDELTResearchProvider(),
        HackerNewsResearchProvider(),
    ])

    router = build_capability_router(
        memory_service,
        forge_job_store=forge_job_store,
        gmail_integration_service=integration_service,
        app_action_handler=app_action_handler,
        inventio_evidence_repository=inventio_evidence_repository,
        inventio_investigation_repository=inventio_investigation_repository,
        inventio_business_repository=inventio_business_repository,
        inventio_research_provider=inventio_research_provider,
        research_handler=research_handler,
        owner_profile_repository=owner_profile_repository,
        weather_context_service=weather_context_service,
    )

    safety_repository = SQLiteSafetyRepository(database)
    safety_enforcement = SafetyEnforcement(
        safety_repository
    )

    return ProductionCapabilityComposition(
        entitlement_resolver=entitlement_resolver,
        role_policy=role_policy,
        operation_policy=operation_policy,
        router=router,
        safety_enforcement=safety_enforcement,
        memory_service=memory_service,
        forge_job_store=forge_job_store,
        forge_project_repository_store=forge_project_repository_store,
        forge_artifact_vault=forge_artifact_vault,
        forge_artifact_store=forge_artifact_store,
        forge_sentinel_coordinator=forge_sentinel_coordinator,
    )
