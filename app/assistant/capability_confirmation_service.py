from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from typing import Callable

from app.assistant.capability_confirmation import CapabilityConfirmation
from app.assistant.execution import CapabilityExecutionRequest
from app.auth.session_security import hash_session_id
from app.identity.tenant import TenantContext
from app.persistence.capability_confirmation import (
    CapabilityConfirmationRepository,
)


CAPABILITY_CONFIRMATION_TTL = timedelta(minutes=5)


class CapabilityConfirmationService:
    """
    Application service for durable, session-bound capability confirmations.

    This service creates authorization records for exact trusted execution
    requests. It never interprets AI proposals and never executes capabilities.

    Confirmation identity is derived from the authenticated TenantContext.
    The raw session ID is hashed before persistence.
    """

    def __init__(
        self,
        repository: CapabilityConfirmationRepository,
        *,
        clock: Callable[[], datetime] | None = None,
        confirmation_ttl: timedelta = CAPABILITY_CONFIRMATION_TTL,
    ) -> None:
        if not isinstance(confirmation_ttl, timedelta):
            raise TypeError("confirmation_ttl must be a timedelta.")
        if confirmation_ttl <= timedelta(0):
            raise ValueError("confirmation_ttl must be positive.")

        self._repository = repository
        self._clock = clock or datetime.now
        self._confirmation_ttl = confirmation_ttl

    def create(
        self,
        request: CapabilityExecutionRequest,
        *,
        tenant: TenantContext,
    ) -> CapabilityConfirmation:
        if not isinstance(request, CapabilityExecutionRequest):
            raise TypeError(
                "request must be a CapabilityExecutionRequest."
            )
        if not isinstance(tenant, TenantContext):
            raise TypeError("tenant must be a TenantContext.")

        principal = tenant.principal

        if principal.business_id != request.business_id:
            raise PermissionError(
                "Capability confirmation business does not match "
                "the authenticated tenant."
            )

        if principal.role is None:
            raise PermissionError(
                "Capability confirmation requires a business role."
            )

        now = self._now()

        confirmation = CapabilityConfirmation(
            confirmation_id=secrets.token_urlsafe(32),
            session_id_hash=hash_session_id(principal.session_id),
            user_id=principal.user_id,
            business_id=tenant.business_id,
            role=principal.role,
            request=request,
            created_at=now,
            expires_at=now + self._confirmation_ttl,
        )

        self._repository.save_exclusive(confirmation)
        return confirmation

    def list_pending_for_tenant(
        self,
        *,
        tenant: TenantContext,
        channel: str | None,
        limit: int = 10,
    ) -> list[CapabilityConfirmation]:
        """Return only live approvals bound to this authenticated session."""
        if not isinstance(tenant, TenantContext):
            raise TypeError("tenant must be a TenantContext.")
        principal = tenant.principal
        if principal.business_id != tenant.business_id:
            raise PermissionError(
                "Authenticated principal does not match the tenant."
            )
        if principal.role is None:
            raise PermissionError(
                "Capability confirmation requires a business role."
            )
        return self._repository.list_pending(
            session_id_hash=hash_session_id(principal.session_id),
            user_id=principal.user_id,
            business_id=tenant.business_id,
            role=principal.role,
            channel=channel,
            now=self._now(),
            limit=limit,
        )

    def consume(
        self,
        confirmation_id: str,
        *,
        tenant: TenantContext,
        channel: str | None,
        integration: str | None,
    ) -> CapabilityConfirmation | None:
        if not isinstance(tenant, TenantContext):
            raise TypeError("tenant must be a TenantContext.")

        principal = tenant.principal

        if principal.business_id != tenant.business_id:
            raise PermissionError(
                "Authenticated principal does not match the tenant."
            )

        if principal.role is None:
            raise PermissionError(
                "Capability confirmation requires a business role."
            )

        return self._repository.consume(
            confirmation_id,
            session_id_hash=hash_session_id(principal.session_id),
            user_id=principal.user_id,
            business_id=tenant.business_id,
            role=principal.role,
            channel=channel,
            integration=integration,
            now=self._now(),
        )

    def consume_for_tenant(
        self,
        confirmation_id: str,
        *,
        tenant: TenantContext,
        channel: str | None,
    ) -> CapabilityConfirmation | None:
        """Consume a confirmation using its stored integration binding.

        The unbound repository lookup is used only to recover the integration
        after validating every caller identity and lifecycle binding. The
        repository's atomic consume then repeats those checks.
        """
        if not isinstance(confirmation_id, str) or not confirmation_id.strip():
            raise ValueError("confirmation_id must be a non-empty string.")
        if not isinstance(tenant, TenantContext):
            raise TypeError("tenant must be a TenantContext.")

        principal = tenant.principal
        if principal.business_id != tenant.business_id:
            raise PermissionError(
                "Authenticated principal does not match the tenant."
            )
        if principal.role is None:
            raise PermissionError(
                "Capability confirmation requires a business role."
            )

        now = self._now()
        confirmation = self._repository.get(confirmation_id)
        if confirmation is None:
            return None

        if (
            confirmation.session_id_hash != hash_session_id(principal.session_id)
            or confirmation.user_id != principal.user_id
            or confirmation.business_id != tenant.business_id
            or confirmation.role is not principal.role
            or confirmation.request.channel != channel
            or confirmation.expires_at <= now
            or confirmation.consumed_at is not None
            or confirmation.revoked_at is not None
        ):
            return None

        return self._repository.consume(
            confirmation_id,
            session_id_hash=hash_session_id(principal.session_id),
            user_id=principal.user_id,
            business_id=tenant.business_id,
            role=principal.role,
            channel=channel,
            integration=confirmation.request.integration,
            now=now,
        )

    def revoke(
        self,
        confirmation_id: str,
        *,
        tenant: TenantContext,
        channel: str | None,
        integration: str | None,
    ) -> bool:
        if not isinstance(tenant, TenantContext):
            raise TypeError("tenant must be a TenantContext.")

        principal = tenant.principal

        if principal.business_id != tenant.business_id:
            raise PermissionError(
                "Authenticated principal does not match the tenant."
            )

        if principal.role is None:
            raise PermissionError(
                "Capability confirmation requires a business role."
            )

        return self._repository.revoke(
            confirmation_id,
            session_id_hash=hash_session_id(principal.session_id),
            user_id=principal.user_id,
            business_id=tenant.business_id,
            role=principal.role,
            channel=channel,
            integration=integration,
            now=self._now(),
        )

    def _now(self) -> datetime:
        now = self._clock()
        if not isinstance(now, datetime):
            raise TypeError("clock must return a datetime.")
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("clock must return a timezone-aware datetime.")
        return now
