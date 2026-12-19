"""Platform-wide conversational permission orchestration."""

from __future__ import annotations

from app.permissions.consent_repository import ConsentProposalRepository
from app.persistence.integration_repository import SQLiteIntegrationRepository
from app.permissions.permission_repository import ConversationPermissionRepository
from app.identity.models import UserRole
from app.permissions.conversation import (
    ConsentReply,
    PERMISSION_CATALOGUE,
    classify_consent_reply,
    detect_permission_request,
)


class ConsentService:
    """Coordinates consent proposals and atomic permission grants.

    Provider authentication remains the responsibility of each integration.
    This service never creates a provider connection or fabricates access.
    """

    def __init__(
        self,
        proposals: ConsentProposalRepository,
        integrations: SQLiteIntegrationRepository,
        permissions: ConversationPermissionRepository | None = None,
    ) -> None:
        if permissions is not None and not isinstance(
            permissions, ConversationPermissionRepository
        ):
            raise TypeError(
                "permissions must be a ConversationPermissionRepository."
            )
        self.proposals = proposals
        self.integrations = integrations
        self.permissions = permissions

    def propose(
        self,
        *,
        session_id: str,
        business_id: str,
        user_id: str,
        channel: str,
        provider: str,
        scope: str,
    ) -> str:
        """Create a short-lived proposal; this does not grant access."""
        proposal_id = self.proposals.create(
            session_id=session_id,
            business_id=business_id,
            user_id=user_id,
            channel=channel,
            provider=provider,
            scope=scope,
        )
        if not isinstance(proposal_id, str) or not proposal_id.strip():
            raise RuntimeError(
                "Consent repository did not return a valid proposal ID."
            )
        return proposal_id

    def approve_existing_connection(
        self,
        *,
        proposal_id: str,
        session_id: str,
        business_id: str,
        user_id: str,
        channel: str,
        connection_id: str,
    ) -> dict[str, str] | None:
        """Grant the exact proposed scope on an authenticated active connection."""
        return self.integrations.approve_consent_proposal(
            proposal_id=proposal_id,
            session_id=session_id,
            business_id=business_id,
            user_id=user_id,
            channel=channel,
            connection_id=connection_id,
        )

    def handle_permission_request(
        self,
        *,
        message: str,
        session_id: str,
        business_id: str,
        user_id: str,
        channel: str,
        role: UserRole,
    ) -> dict | None:
        """Create an owner-approved pending proposal; this does not grant permission."""
        if role is not UserRole.OWNER:
            return {"status": "owner_required"}

        definition = detect_permission_request(message)
        if definition is None:
            return None

        if self.has_platform_permission(
            business_id=business_id,
            user_id=user_id,
            provider=definition.provider,
            scope=definition.scope,
        ):
            return None

        proposal_id = self.propose(
            session_id=session_id,
            business_id=business_id,
            user_id=user_id,
            channel=channel,
            provider=definition.provider,
            scope=definition.scope,
        )
        return {
            "status": "permission_required",
            "proposal_id": proposal_id,
            "provider": definition.provider,
            "scope": definition.scope,
            "purpose": definition.purpose,
            "description": definition.description,
        }

    def handle_conversational_reply(
        self,
        *,
        message: str,
        session_id: str,
        business_id: str,
        user_id: str,
        channel: str,
    ) -> dict | None:
        """Resolve one unambiguous pending proposal from an explicit spoken reply."""
        decision = classify_consent_reply(message)
        if decision is ConsentReply.UNCLEAR:
            return None

        pending = self.proposals.get_pending(
            session_id=session_id,
            business_id=business_id,
            user_id=user_id,
            channel=channel,
        )
        if not pending:
            return None
        if len(pending) != 1:
            return {"status": "ambiguous", "count": len(pending)}

        proposal = pending[0]
        identity = {
            "proposal_id": proposal["proposal_id"],
            "session_id": session_id,
            "business_id": business_id,
            "user_id": user_id,
            "channel": channel,
        }

        if decision is ConsentReply.DENY:
            result = self.deny(**identity)
            return {"status": "denied", **result}

        is_platform_permission = any(
            item.provider == proposal["provider"]
            and item.scope == proposal["scope"]
            for item in PERMISSION_CATALOGUE
        )
        if not is_platform_permission:
            return {
                "status": "provider_auth_required",
                "provider": proposal["provider"],
                "scope": proposal["scope"],
            }

        result = self.approve_platform_permission(**identity)
        if result is None:
            return {"status": "expired_or_unavailable"}
        return {"status": "approved", **result}

    def approve_platform_permission(
        self,
        *,
        proposal_id: str,
        session_id: str,
        business_id: str,
        user_id: str,
        channel: str,
    ) -> dict | None:
        """Atomically grant a catalogue-defined platform permission."""
        if self.permissions is None:
            return None
        return self.permissions.approve_proposal(
            proposal_id=proposal_id,
            session_id=session_id,
            business_id=business_id,
            user_id=user_id,
            channel=channel,
        )

    def has_platform_permission(
        self,
        *,
        business_id: str,
        user_id: str,
        provider: str,
        scope: str,
    ) -> bool:
        """Check an active platform permission for this exact owner and scope."""
        if self.permissions is None:
            return False
        return self.permissions.has_permission(
            business_id=business_id,
            user_id=user_id,
            provider=provider,
            scope=scope,
        )

    def revoke_platform_permission(
        self,
        *,
        session_id: str,
        business_id: str,
        user_id: str,
        provider: str,
        scope: str,
        channel: str,
    ) -> bool:
        """Revoke an exact platform permission through an authenticated owner session."""
        if self.permissions is None:
            return False
        return self.permissions.revoke(
            session_id=session_id,
            business_id=business_id,
            user_id=user_id,
            provider=provider,
            scope=scope,
            channel=channel,
        )

    def deny(
        self,
        *,
        proposal_id: str,
        session_id: str,
        business_id: str,
        user_id: str,
        channel: str,
    ) -> dict[str, str]:
        """Deny a proposal without granting or changing integration access."""
        result = self.proposals.resolve(
            proposal_id=proposal_id,
            session_id=session_id,
            business_id=business_id,
            user_id=user_id,
            channel=channel,
            approved=False,
        )
        if result.get("approved") is not False:
            raise RuntimeError("Consent denial was not recorded.")
        return result
