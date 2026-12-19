from __future__ import annotations

import json
from urllib.parse import parse_qs, urlparse

import pytest

from app.research.brave_search_provider import BraveSearchResearchProvider
from app.research.errors import (
    ResearchProviderTimeout,
    ResearchProviderUnavailable,
)
from app.research.request import ResearchRequest


class FakeResponse:
    def __init__(self, payload: object) -> None:
        self.raw = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def read(self, size: int = -1) -> bytes:
        return self.raw[:size]


def make_request(query: str = "South African renewable energy policy") -> ResearchRequest:
    return ResearchRequest(
        business_id="business-1",
        query=query,
        category="general",
    )


def make_payload() -> dict:
    return {
        "web": {
            "results": [
                {
                    "title": "Energy Department",
                    "url": "https://www.example.org/energy",
                    "description": "The department published an energy policy update.",
                },
                {
                    "title": "Energy Research",
                    "url": "https://research.example.org/report",
                    "description": "The report discusses renewable energy investment.",
                },
            ]
        }
    }


def test_provider_maps_real_search_response_to_research_result(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout):
        captured["request"] = request
        captured["timeout"] = timeout
        return FakeResponse(make_payload())

    monkeypatch.setattr(
        "app.research.brave_search_provider.urlopen",
        fake_urlopen,
    )
    provider = BraveSearchResearchProvider(api_key="test-secret")

    result = provider.research(make_request())

    assert result.business_id == "business-1"
    assert result.query == "South African renewable energy policy"
    assert len(result.sources) == 2
    assert len(result.findings) == 2
    assert result.sources[0].publisher == "www.example.org"
    assert result.sources[0].retrieved_at.endswith("+00:00")
    assert "not independent verification" in result.limitations[0]

    request = captured["request"]
    assert request.full_url.startswith(BraveSearchResearchProvider.ENDPOINT)
    assert request.get_header("X-subscription-token") == "test-secret"
    assert captured["timeout"] == BraveSearchResearchProvider.TIMEOUT_SECONDS
    assert parse_qs(urlparse(request.full_url).query)["country"] == ["ZA"]


def test_provider_rejects_missing_api_key(monkeypatch):
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY", raising=False)

    with pytest.raises(ResearchProviderUnavailable, match="BRAVE_SEARCH_API_KEY"):
        BraveSearchResearchProvider()


def test_provider_rejects_query_over_api_limit():
    provider = BraveSearchResearchProvider(api_key="test-secret")

    with pytest.raises(ValueError, match="600 characters"):
        provider.research(make_request("x" * 601))


def test_provider_rejects_more_than_75_query_words():
    provider = BraveSearchResearchProvider(api_key="test-secret")

    with pytest.raises(ValueError, match="75 words"):
        provider.research(make_request(" ".join(["word"] * 76)))


def test_provider_deduplicates_sources_and_rejects_unsafe_urls(monkeypatch):
    payload = {
        "web": {
            "results": [
                {
                    "title": "First",
                    "url": "https://example.org/page",
                    "description": "First excerpt.",
                },
                {
                    "title": "Duplicate",
                    "url": "https://example.org/page",
                    "description": "Duplicate excerpt.",
                },
                {
                    "title": "Local",
                    "url": "http://127.0.0.1/private",
                    "description": "Must not be included.",
                },
                {
                    "title": "Credentials",
                    "url": "https://user:pass@example.org/private",
                    "description": "Must not be included.",
                },
            ]
        }
    }

    monkeypatch.setattr(
        "app.research.brave_search_provider.urlopen",
        lambda request, timeout: FakeResponse(payload),
    )
    provider = BraveSearchResearchProvider(api_key="test-secret")

    result = provider.research(make_request())

    assert len(result.sources) == 1
    assert result.sources[0].url == "https://example.org/page"


def test_provider_returns_a_valid_empty_result(monkeypatch):
    monkeypatch.setattr(
        "app.research.brave_search_provider.urlopen",
        lambda request, timeout: FakeResponse({"web": {"results": []}}),
    )
    provider = BraveSearchResearchProvider(api_key="test-secret")

    result = provider.research(make_request())

    assert result.sources == ()
    assert result.findings == ()
    assert "no usable web sources" in result.summary


def test_provider_rejects_malformed_response(monkeypatch):
    class InvalidResponse(FakeResponse):
        def __init__(self):
            self.raw = b"not-json"

    monkeypatch.setattr(
        "app.research.brave_search_provider.urlopen",
        lambda request, timeout: InvalidResponse(),
    )
    provider = BraveSearchResearchProvider(api_key="test-secret")

    with pytest.raises(ResearchProviderUnavailable, match="invalid response"):
        provider.research(make_request())


def test_provider_converts_timeout(monkeypatch):
    def timeout(request, timeout):
        raise TimeoutError("private transport detail")

    monkeypatch.setattr(
        "app.research.brave_search_provider.urlopen",
        timeout,
    )
    provider = BraveSearchResearchProvider(api_key="test-secret")

    with pytest.raises(ResearchProviderTimeout):
        provider.research(make_request())
