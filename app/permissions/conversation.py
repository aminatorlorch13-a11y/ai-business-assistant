"""Deterministic language classification for conversational permissions.

This module identifies intent only. It never grants, revokes, or authenticates
provider access.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re


class ConsentReply(str, Enum):
    APPROVE = "approve"
    DENY = "deny"
    UNCLEAR = "unclear"


@dataclass(frozen=True)
class PermissionDefinition:
    provider: str
    scope: str
    purpose: str
    description: str
    request_phrases: tuple[str, ...] = ()


# This catalogue is the trusted source of permission names and purposes.
# Add a definition only when the corresponding provider capability exists.
PERMISSION_CATALOGUE: tuple[PermissionDefinition, ...] = (
    PermissionDefinition(
        provider="weatherapi",
        scope="weather.current.read",
        purpose="local weather information",
        description="Read current weather conditions for a location you provide.",
        request_phrases=(
            "weather", "forecast", "temperature", "is it raining",
            "will it rain", "rain today", "current conditions",
        ),
    ),
)


def classify_consent_reply(message: str) -> ConsentReply:
    """Classify a short reply to one specific, still-pending consent proposal."""
    if not isinstance(message, str):
        return ConsentReply.UNCLEAR

    normalized = re.sub(r"\s+", " ", message.strip().casefold())
    if not normalized:
        return ConsentReply.UNCLEAR

    affirmative = {
        "yes",
        "yes please",
        "i agree",
        "i approve",
        "i consent",
        "you have my permission",
        "allow access",
        "grant access",
        "go ahead",
        "that's fine",
        "that is fine",
        "okay",
        "ok",
        "sure",
    }
    negative = {
        "no",
        "no thanks",
        "not now",
        "i do not agree",
        "i don't agree",
        "i do not approve",
        "i don't approve",
        "i do not consent",
        "i don't consent",
        "i refuse",
        "deny access",
        "do not allow access",
        "don't allow access",
        "cancel",
    }

    if normalized in affirmative:
        return ConsentReply.APPROVE
    if normalized in negative:
        return ConsentReply.DENY
    return ConsentReply.UNCLEAR



def detect_permission_request(message: str) -> PermissionDefinition | None:
    """Recognise a direct weather request without treating casual mentions as consent."""
    if not isinstance(message, str):
        return None

    normalized = re.sub(r"\s+", " ", message.strip().casefold())
    if not normalized:
        return None

    request_patterns = (
        r"\bwhat(?:'s| is) the weather\b",
        r"\bhow(?:'s| is) the weather\b",
        r"\bweather (?:today|tomorrow|right now|this week)\b",
        r"\b(?:check|get|show|tell me) (?:the )?(?:weather|forecast|temperature)\b",
        r"\b(?:is it raining|will it rain|what is the temperature)\b",
        r"\b(?:current )?(?:weather|forecast)\b",
    )
    if any(re.search(pattern, normalized) for pattern in request_patterns):
        return next(
            (
                item for item in PERMISSION_CATALOGUE
                if item.provider == "weatherapi"
                and item.scope == "weather.current.read"
            ),
            None,
        )

    return None
