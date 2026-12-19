"""Durable owner-controlled permissions for platform services and integrations."""
from __future__ import annotations

from datetime import datetime, timezone
import secrets

from app.auth.session_security import hash_session_id
from app.persistence.database import SQLiteDatabase
from app.permissions.conversation import PERMISSION_CATALOGUE


class ConversationPermissionRepository:
    """Atomically grants and revokes exact, catalogue-defined permission scopes."""

    def __init__(self, database: SQLiteDatabase) -> None:
        if not isinstance(database, SQLiteDatabase):
            raise TypeError("database must be a SQLiteDatabase.")
        self._database = database

    def approve_proposal(
        self,
        *,
        proposal_id: str,
        session_id: str,
        business_id: str,
        user_id: str,
        channel: str,
    ) -> dict | None:
        values = (proposal_id, session_id, business_id, user_id, channel)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise ValueError("Consent approval identity is required.")

        now = datetime.now(timezone.utc).isoformat()
        session_hash = hash_session_id(session_id)

        with self._database.transaction() as connection:
            session = connection.execute(
                """
                SELECT role FROM sessions
                WHERE session_id_hash = ?
                  AND user_id = ? AND business_id = ?
                  AND revoked_at IS NULL AND expires_at > ?
                """,
                (session_hash, user_id, business_id, now),
            ).fetchone()
            if session is None:
                raise PermissionError("An active authenticated session is required.")
            if session["role"] != "owner":
                raise PermissionError("Only the business owner can grant permissions.")

            proposal = connection.execute(
                """
                SELECT provider, scope, expires_at
                FROM conversation_consent_proposals
                WHERE proposal_id = ? AND session_id_hash = ?
                  AND business_id = ? AND user_id = ?
                  AND channel = ? AND status = 'pending'
                """,
                (proposal_id, session_hash, business_id, user_id, channel),
            ).fetchone()
            if proposal is None:
                return None

            if proposal["expires_at"] <= now:
                connection.execute(
                    """
                    UPDATE conversation_consent_proposals
                    SET status = 'expired', resolved_at = ?
                    WHERE proposal_id = ? AND status = 'pending'
                    """,
                    (now, proposal_id),
                )
                return None

            definition = next(
                (
                    item for item in PERMISSION_CATALOGUE
                    if item.provider == proposal["provider"]
                    and item.scope == proposal["scope"]
                ),
                None,
            )
            if definition is None:
                raise PermissionError("This permission is not in the trusted catalogue.")

            existing = connection.execute(
                """
                SELECT permission_id FROM conversation_permissions
                WHERE business_id = ? AND user_id = ?
                  AND provider = ? AND scope = ? AND revoked_at IS NULL
                """,
                (business_id, user_id, definition.provider, definition.scope),
            ).fetchone()
            if existing is not None:
                raise PermissionError("This permission is already active.")

            permission_id = secrets.token_urlsafe(32)
            connection.execute(
                """
                INSERT INTO conversation_permissions (
                    permission_id, business_id, user_id, provider, scope,
                    purpose, grant_channel, grant_session_id_hash,
                    consent_proposal_id, granted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    permission_id, business_id, user_id,
                    definition.provider, definition.scope,
                    definition.purpose, channel, session_hash,
                    proposal_id, now,
                ),
            )
            updated = connection.execute(
                """
                UPDATE conversation_consent_proposals
                SET status = 'approved', resolved_at = ?
                WHERE proposal_id = ? AND status = 'pending'
                  AND expires_at > ?
                """,
                (now, proposal_id, now),
            )
            if updated.rowcount != 1:
                raise RuntimeError("Consent proposal changed during approval.")

            return {
                "permission_id": permission_id,
                "provider": definition.provider,
                "scope": definition.scope,
                "purpose": definition.purpose,
                "granted_at": now,
            }

    def has_permission(
        self, *, business_id: str, user_id: str,
        provider: str, scope: str,
    ) -> bool:
        with self._database.connection() as connection:
            row = connection.execute(
                """
                SELECT 1 FROM conversation_permissions
                WHERE business_id = ? AND user_id = ?
                  AND provider = ? AND scope = ? AND revoked_at IS NULL
                """,
                (business_id, user_id, provider, scope),
            ).fetchone()
        return row is not None

    def revoke(
        self, *, session_id: str, business_id: str, user_id: str,
        provider: str, scope: str, channel: str,
    ) -> bool:
        values = (session_id, business_id, user_id, provider, scope, channel)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise ValueError("Revocation identity and permission scope are required.")

        now = datetime.now(timezone.utc).isoformat()
        session_hash = hash_session_id(session_id)
        with self._database.transaction() as connection:
            session = connection.execute(
                """
                SELECT role FROM sessions
                WHERE session_id_hash = ? AND user_id = ?
                  AND business_id = ? AND revoked_at IS NULL
                  AND expires_at > ?
                """,
                (session_hash, user_id, business_id, now),
            ).fetchone()
            if session is None:
                raise PermissionError("An active authenticated session is required.")
            if session["role"] != "owner":
                raise PermissionError("Only the business owner can revoke permissions.")

            updated = connection.execute(
                """
                UPDATE conversation_permissions
                SET revoked_at = ?, revoked_by_user_id = ?, revoke_channel = ?
                WHERE business_id = ? AND user_id = ?
                  AND provider = ? AND scope = ? AND revoked_at IS NULL
                """,
                (now, user_id, channel, business_id, user_id, provider, scope),
            )
            return updated.rowcount == 1
