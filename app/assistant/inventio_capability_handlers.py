from __future__ import annotations

import hashlib
import json
import math
import time
import uuid
from collections.abc import Mapping

from app.assistant.capability import Capability
from app.assistant.execution import (
    CapabilityExecutionRequest,
    CapabilityExecutionResult,
)
from app.inventio.domain import (
    EvidenceRecord,
    EvidenceType,
    InvestigationState,
    VerificationLevel,
)
from app.research.policy import ResearchPolicy
from app.research.request import ResearchRequest
from app.research.service import ResearchService
from app.research.result_validator import ResearchResultValidator
from app.models.business import Business


class InventioCapabilityHandlers:
    """Tenant-scoped INVENTIO research and evidence operations."""

    MAX_RESEARCH_NETWORK_SECONDS = 48

    def __init__(
        self,
        evidence_repository,
        investigation_repository=None,
        business_repository=None,
        research_provider=None,
    ) -> None:
        if not callable(getattr(evidence_repository, "verify_integrity", None)):
            raise TypeError("evidence_repository must provide verify_integrity.")

        self._evidence_repository = evidence_repository
        self._investigations = investigation_repository
        self._businesses = business_repository
        self._research_provider = research_provider

    @staticmethod
    def _validate_request(request, operation):
        if not isinstance(request, CapabilityExecutionRequest):
            raise TypeError("request must be a CapabilityExecutionRequest.")
        if request.capability is not Capability.INVENTIO:
            raise ValueError("Incorrect capability for INVENTIO handler.")
        if request.operation != operation:
            raise ValueError("Unsupported INVENTIO operation.")

    @staticmethod
    def _identifier(arguments, name):
        value = arguments.get(name)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} is required.")
        return value.strip()

    def verify_evidence_integrity(
        self,
        request: CapabilityExecutionRequest,
    ) -> CapabilityExecutionResult:
        self._validate_request(request, "verify_evidence_integrity")
        investigation_id = self._identifier(
            request.arguments, "investigation_id"
        )
        evidence_id = self._identifier(request.arguments, "evidence_id")

        valid = self._evidence_repository.verify_integrity(
            request.business_id,
            investigation_id,
            evidence_id,
        )

        return CapabilityExecutionResult(
            success=True,
            capability=Capability.INVENTIO,
            operation="verify_evidence_integrity",
            business_id=request.business_id,
            data={
                "investigation_id": investigation_id,
                "evidence_id": evidence_id,
                "integrity_valid": valid,
            },
        )

    def research(self, request: CapabilityExecutionRequest):
        self._validate_request(request, "research")

        if any(
            item is None
            for item in (
                self._investigations,
                self._businesses,
                self._research_provider,
            )
        ):
            raise RuntimeError("INVENTIO research dependencies are unavailable.")

        arguments = request.arguments
        if not isinstance(arguments, Mapping):
            raise ValueError("Research arguments must be an object.")
        if set(arguments) - {"investigation_id", "query"}:
            raise ValueError("Unsupported INVENTIO research arguments.")

        investigation_id = self._identifier(arguments, "investigation_id")
        query = self._identifier(arguments, "query")
        if len(query) > 600:
            raise ValueError("Research query cannot exceed 600 characters.")

        investigation = self._investigations.get(
            request.business_id, investigation_id
        )
        if investigation is None:
            raise LookupError("Investigation not found.")

        if investigation["state"] not in {
            InvestigationState.FORMALISE,
            InvestigationState.HYPOTHESISE,
        }:
            raise PermissionError(
                "Research is only permitted during formalisation or hypothesis work."
            )

        budget = investigation["budget"]
        if budget.remaining_time_seconds < self.MAX_RESEARCH_NETWORK_SECONDS:
            raise PermissionError(
                "Insufficient remaining time budget for the configured research providers."
            )
        if budget.remaining_tokens <= 0:
            raise PermissionError("The investigation token budget is exhausted.")

        business = self._businesses.get(request.business_id)
        if not isinstance(business, Business):
            raise LookupError("The authorised business record was not found.")

        service = ResearchService(
            business=business,
            provider=self._research_provider,
            policy=ResearchPolicy(
                enabled=True,
                allowed_categories=frozenset({"general"}),
            ),
            result_validator=ResearchResultValidator(),
        )

        started = time.monotonic()
        result = service.research(
            ResearchRequest(
                business_id=request.business_id,
                query=query,
                category="general",
                requester=request.actor_user_id or "authenticated_user",
            )
        )
        elapsed_seconds = max(1, math.ceil(time.monotonic() - started))

        updated = self._investigations.consume_budget(
            request.business_id,
            investigation_id,
            time_seconds=elapsed_seconds,
        )

        payload = {
            "query": result.query,
            "summary": result.summary,
            "findings": [
                {
                    "statement": finding.statement,
                    "significance": finding.significance,
                    "source_url": finding.source_url,
                }
                for finding in result.findings
            ],
            "sources": [
                {"title": source.title, "url": source.url}
                for source in result.sources
            ],
            "limitations": list(result.limitations),
        }
        canonical = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

        evidence = self._evidence_repository.append(
            EvidenceRecord(
                evidence_id=str(uuid.uuid4()),
                business_id=request.business_id,
                investigation_id=investigation_id,
                evidence_type=EvidenceType.SOURCE,
                source="Amination multi-source research",
                description=result.summary,
                content_sha256=digest,
                verification_level=VerificationLevel.RESEARCH_SUPPORTED,
                independently_verified=False,
                metadata={
                    "query": query,
                    "findings_count": str(len(result.findings)),
                    "sources_count": str(len(result.sources)),
                    "limitations_count": str(len(result.limitations)),
                    "usage_time_seconds": str(elapsed_seconds),
                    "cost_metered": "false",
                    "tokens_metered": "false",
                },
            )
        )

        return CapabilityExecutionResult(
            success=True,
            capability=Capability.INVENTIO,
            operation="research",
            business_id=request.business_id,
            data={
                "investigation_id": investigation_id,
                "evidence_id": evidence.evidence_id,
                "evidence_version": evidence.version,
                "summary": result.summary,
                "findings": payload["findings"],
                "sources": payload["sources"],
                "limitations": payload["limitations"],
                "usage": {
                    "time_seconds": elapsed_seconds,
                    "cost_minor": 0,
                    "tokens": 0,
                    "cost_metered": False,
                    "tokens_metered": False,
                    "remaining_time_seconds": updated["budget"].remaining_time_seconds,
                },
                "verification_level": VerificationLevel.RESEARCH_SUPPORTED.value,
                "independently_verified": False,
                "content_trust": "untrusted_external_research",
            },
        )
