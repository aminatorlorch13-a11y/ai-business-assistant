from __future__ import annotations

from datetime import datetime, timedelta, timezone
import secrets

from app.auth.session_security import hash_session_id
from app.persistence.database import SQLiteDatabase


class ConsentProposalRepository:
    """Stores expiring consent proposals bound to a real authenticated session."""

    def __init__(self, database: SQLiteDatabase) -> None:
        if not isinstance(database, SQLiteDatabase):
            raise TypeError("database must be a SQLiteDatabase.")
        self._database = database

    def create(
        self,
        *,
        session_id: str,
        business_id: str,
        user_id: str,
        channel: str,
        provider: str,
        scope: str,
        expires_in: timedelta = timedelta(minutes=10),
    ) -> str:
        values = (session_id, business_id, user_id, channel, provider, scope)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise ValueError("Consent proposal identity and scope fields are required.")
        if not isinstance(expires_in, timedelta) or expires_in <= timedelta(0):
            raise ValueError("expires_in must be a positive timedelta.")
        if expires_in > timedelta(hours=1):
            raise ValueError("Consent proposals cannot remain pending for more than one hour.")

        now = datetime.now(timezone.utc)
        created_at = now.isoformat()
        expires_at = (now + expires_in).isoformat()
        session_hash = hash_session_id(session_id)
        proposal_id = secrets.token_urlsafe(32)

        with self._database.transaction() as connection:
            session = connection.execute(
                """
                SELECT 1
                FROM sessions
                WHERE session_id_hash = ?
                  AND user_id = ?
                  AND business_id = ?
                  AND revoked_at IS NULL
                  AND expires_at > ?
                """,
                (session_hash, user_id, business_id, created_at),
            ).fetchone()
            if session is None:
                raise PermissionError("An active authenticated session is required.")

            connection.execute(
                """
                UPDATE conversation_consent_proposals
                SET status = 'cancelled', resolved_at = ?
                WHERE session_id_hash = ?
                  AND business_id = ?
                  AND user_id = ?
                  AND provider = ?
                  AND scope = ?
                  AND channel = ?
                  AND status = 'pending'
                """,
                (
                    created_at,
                    session_hash,
                    business_id,
                    user_id,
                    provider,
                    scope,
                    channel,
                ),
            )
            connection.execute(
                """
                INSERT INTO conversation_consent_proposals (
                    proposal_id, session_id_hash, business_id, user_id,
                    channel, provider, scope, status, created_at, expires_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                """,
                (
                    proposal_id,
                    session_hash,
                    business_id,
                    user_id,
                    channel,
                    provider,
                    scope,
                    created_at,
                    expires_at,
                ),
            )

        return proposal_id

    def get_pending(
        self,
        *,
        session_id: str,
        business_id: str,
        user_id: str,
        channel: str,
    ) -> list[dict[str, str]]:
        """Return unexpired proposals bound to this authenticated conversation."""
        from datetime import datetime, timezone

        values = (session_id, business_id, user_id, channel)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise ValueError("Pending consent identity is required.")

        now = datetime.now(timezone.utc).isoformat()
        session_hash = hash_session_id(session_id)

        with self._database.transaction() as connection:
            connection.execute(
                """
                UPDATE conversation_consent_proposals
                SET status = 'expired', resolved_at = ?
                WHERE session_id_hash = ? AND business_id = ?
                  AND user_id = ? AND channel = ?
                  AND status = 'pending' AND expires_at <= ?
                """,
                (now, session_hash, business_id, user_id, channel, now),
            )
            rows = connection.execute(
                """
                SELECT proposal_id, provider, scope, expires_at
                FROM conversation_consent_proposals
                WHERE session_id_hash = ? AND business_id = ?
                  AND user_id = ? AND channel = ?
                  AND status = 'pending' AND expires_at > ?
                ORDER BY created_at DESC
                """,
                (session_hash, business_id, user_id, channel, now),
            ).fetchall()

        return [dict(row) for row in rows]

    def resolve(
        self,
        *,
        proposal_id: str,
        session_id: str,
        business_id: str,
        user_id: str,
        channel: str,
        approved: bool,
    ) -> dict | None:
        if not isinstance(proposal_id, str) or not proposal_id.strip():
            raise ValueError("proposal_id is required.")
        values = (session_id, business_id, user_id, channel)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise ValueError("Authenticated session identity is required.")
        if not isinstance(approved, bool):
            raise TypeError("approved must be a boolean.")
        if approved:
            raise ValueError(
                "Approval must use SQLiteIntegrationRepository.approve_consent_proposal "
                "so permission granting and proposal approval are atomic."
            )

        now = datetime.now(timezone.utc)
        now_text = now.isoformat()
        session_hash = hash_session_id(session_id)
        target_status = "denied"

        with self._database.transaction() as connection:
            session = connection.execute(
                """
                SELECT 1
                FROM sessions
                WHERE session_id_hash = ?
                  AND user_id = ?
                  AND business_id = ?
                  AND revoked_at IS NULL
                  AND expires_at > ?
                """,
                (session_hash, user_id, business_id, now_text),
            ).fetchone()
            if session is None:
                raise PermissionError("An active authenticated session is required.")

            row = connection.execute(
                """
                SELECT proposal_id, provider, scope, expires_at
                FROM conversation_consent_proposals
                WHERE proposal_id = ?
                  AND session_id_hash = ?
                  AND business_id = ?
                  AND user_id = ?
                  AND channel = ?
                  AND status = 'pending'
                """,
                (
                    proposal_id,
                    session_hash,
                    business_id,
                    user_id,
                    channel,
                ),
            ).fetchone()

            if row is None:
                return None

            if row["expires_at"] <= now_text:
                connection.execute(
                    """
                    UPDATE conversation_consent_proposals
                    SET status = 'expired', resolved_at = ?
                    WHERE proposal_id = ? AND status = 'pending'
                    """,
                    (now_text, proposal_id),
                )
                return None

            updated = connection.execute(
                """
                UPDATE conversation_consent_proposals
                SET status = ?, resolved_at = ?
                WHERE proposal_id = ?
                  AND status = 'pending'
                  AND expires_at > ?
                """,
                (target_status, now_text, proposal_id, now_text),
            )
            if updated.rowcount != 1:
                return None

            return {
                "proposal_id": row["proposal_id"],
                "provider": row["provider"],
                "scope": row["scope"],
                "approved": approved,
                "resolved_at": now_text,
            }
