"""Authenticated event ingestion and owner attention-policy orchestration."""

import json
import re

from app.owner.attention_policy import OwnerAttentionPolicy
from app.owner.attention_events import SEVERITIES


_EVENT_TYPE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_.-]{0,99}$")


class OwnerAttentionService:
    """Evaluate and persist events within an authenticated owner boundary."""

    MAX_TITLE_LENGTH = 200
    MAX_DETAILS_LENGTH = 4000
    MAX_IDEMPOTENCY_LENGTH = 200
    MAX_PAYLOAD_BYTES = 16_384

    def __init__(
        self,
        lifestyle_service,
        event_repository,
        policy=None,
        *,
        communication_service=None,
    ):
        self.lifestyle = lifestyle_service
        self.events = event_repository
        self.policy = policy or OwnerAttentionPolicy
        self.communication_service = communication_service

    @staticmethod
    def _required_text(value, name, maximum):
        if not isinstance(value, str):
            raise TypeError(f"{name} must be text.")
        value = value.strip()
        if not value:
            raise ValueError(f"{name} is required.")
        if len(value) > maximum:
            raise ValueError(f"{name} exceeds its maximum length.")
        return value

    @classmethod
    def _validate_payload(cls, payload):
        if payload is None:
            return {}

        if not isinstance(payload, dict):
            raise TypeError("Event payload must be an object.")

        try:
            encoded = json.dumps(
                payload,
                separators=(",", ":"),
                allow_nan=False,
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("Event payload must contain valid JSON data.") from exc

        if len(encoded.encode("utf-8")) > cls.MAX_PAYLOAD_BYTES:
            raise ValueError("Event payload exceeds the size limit.")

        return payload

    def ingest(
        self,
        principal,
        business_id,
        *,
        idempotency_key,
        event_type,
        severity,
        title,
        details="",
        payload=None,
        now=None,
    ):
        """Evaluate and persist one event for an authenticated owner."""

        # This verifies the authenticated user and business membership.
        user_id = self.lifestyle.identity(principal, business_id)

        idempotency_key = self._required_text(
            idempotency_key, "Idempotency key",
            self.MAX_IDEMPOTENCY_LENGTH,
        )
        event_type = self._required_text(
            event_type, "Event type", 100,
        )
        if not _EVENT_TYPE.fullmatch(event_type):
            raise ValueError("Invalid event type format.")

        title = self._required_text(
            title, "Event title", self.MAX_TITLE_LENGTH,
        )

        if not isinstance(details, str):
            raise TypeError("Event details must be text.")
        if len(details) > self.MAX_DETAILS_LENGTH:
            raise ValueError("Event details exceed the size limit.")

        if severity not in SEVERITIES:
            raise ValueError("Invalid event severity.")

        payload = self._validate_payload(payload)

        preferences = self.lifestyle.get_preferences(
            principal, business_id,
        )

        decision = self.policy.evaluate(
            preferences,
            severity,
            now=now,
        )

        event = self.events.create(
            business_id,
            user_id,
            idempotency_key=idempotency_key,
            event_type=event_type,
            severity=severity,
            title=title,
            details=details,
            payload=payload,
            decision=decision,
        )

        # Queue immediate events through the consent-checked communication
        # service. Repeated ingestion remains safe through event idempotency.
        if (
            self.communication_service is not None
            and event.action in {"interrupt", "deliver"}
        ):
            self.communication_service.queue_event_delivery(
                principal,
                business_id,
                event_id=event.event_id,
            )


        return event

    def build_owner_briefing(self, principal, business_id, *, limit=50):
        """Build an authenticated, tenant-scoped report of owner attention."""
        from datetime import datetime, timezone

        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Briefing limit must be between 1 and 100.")

        user_id = self.lifestyle.identity(principal, business_id)
        events = self.events.list_events(
            business_id, user_id, limit=limit,
        )

        sections = {
            "delivery_confirmed": [],
            "owner_acknowledged": [],
            "failed_or_not_delivered": [],
            "waiting_or_deferred": [],
        }
        destinations = {
            "delivered": "delivery_confirmed",
            "acknowledged": "owner_acknowledged",
            "failed": "failed_or_not_delivered",
            "queued": "waiting_or_deferred",
            "deferred": "waiting_or_deferred",
            "briefing": "waiting_or_deferred",
        }

        for event in events:
            section = destinations.get(event.status)
            if section is None:
                continue

            sections[section].append({
                "event_id": event.event_id,
                "type": event.event_type,
                "severity": event.severity,
                "title": event.title,
                "details": event.details,
                "action": event.action,
                "status": event.status,
                "decision_reason": event.reason,
                "quiet_hours_active": event.quiet_hours_active,
                "created_at": event.created_at,
                "updated_at": event.updated_at,
                "delivered_at": event.delivered_at,
                "acknowledged_at": event.acknowledged_at,
                "failure_reason": event.failure_reason,
                "attempts": event.attempts,
            })

        counts = {
            name: len(items)
            for name, items in sections.items()
        }

        return {
            "business_id": business_id,
            "owner_user_id": user_id,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "events_included": sum(counts.values()),
            "counts": counts,
            "sections": sections,
            "limitations": [
                "Delivery confirmation does not prove that the underlying business task was completed.",
                "Owner acknowledgement does not by itself prove that an issue was resolved.",
                "Only recorded attention events are included; unrecorded activity cannot be reported.",
            ],
        }
