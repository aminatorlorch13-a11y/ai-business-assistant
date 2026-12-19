from __future__ import annotations

from datetime import datetime, timezone
import uuid

from app.persistence.database import SQLiteDatabase


class SQLiteAssistantGreetingRepository:
    """Stores generated greetings separately for each user and business."""

    def __init__(self, database: SQLiteDatabase) -> None:
        if not isinstance(database, SQLiteDatabase):
            raise TypeError("database must be a SQLiteDatabase.")
        self._database = database

    def recent(self, business_id: str, user_id: str, limit: int = 12) -> list[str]:
        if not business_id or not user_id:
            raise ValueError("business_id and user_id are required.")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 30:
            raise ValueError("limit must be between 1 and 30.")
        with self._database.connection() as connection:
            rows = connection.execute(
                """
                SELECT greeting
                FROM assistant_greeting_history
                WHERE business_id = ? AND user_id = ?
                ORDER BY created_at DESC, greeting_id DESC
                LIMIT ?
                """,
                (business_id, user_id, limit),
            ).fetchall()
        return [row["greeting"] for row in reversed(rows)]

    def record(self, business_id: str, user_id: str, greeting: str) -> None:
        if not isinstance(business_id, str) or not business_id.strip():
            raise ValueError("business_id is required.")
        if not isinstance(user_id, str) or not user_id.strip():
            raise ValueError("user_id is required.")
        if not isinstance(greeting, str) or not greeting.strip() or len(greeting) > 1200:
            raise ValueError("greeting must contain between 1 and 1200 characters.")

        with self._database.transaction() as connection:
            connection.execute(
                """
                INSERT INTO assistant_greeting_history
                    (greeting_id, business_id, user_id, greeting, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    uuid.uuid4().hex,
                    business_id,
                    user_id,
                    greeting.strip(),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            connection.execute(
                """
                DELETE FROM assistant_greeting_history
                WHERE business_id = ? AND user_id = ?
                  AND greeting_id NOT IN (
                      SELECT greeting_id
                      FROM assistant_greeting_history
                      WHERE business_id = ? AND user_id = ?
                      ORDER BY created_at DESC, greeting_id DESC
                      LIMIT 30
                  )
                """,
                (business_id, user_id, business_id, user_id),
            )
