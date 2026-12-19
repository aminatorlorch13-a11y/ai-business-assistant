import json
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pytest

from app.research import free_search_providers as providers
from app.research.errors import ResearchProviderError
from app.research.request import ResearchRequest


def make_request():
    return ResearchRequest(
        business_id="business-1",
        query="renewable energy",
        category="general",
    )


def assert_request_identity(result, request):
    assert result.business_id == request.business_id
    assert result.query == request.query


def assert_attribution(result):
    assert result.sources
    assert result.findings

    source_urls = {source.url for source in result.sources}

    for finding in result.findings:
        assert finding.source_url in source_urls


def test_duckduckgo_parses_result_and_attributes_finding():
    request = make_request()
    html = """
    <div class="result">
      <a class="result__a"
         href="https://example.com/renewable">
         Renewable Energy
      </a>
      <div class="result__snippet">
        Renewable energy comes from naturally replenished sources.
      </div>
    </div>
    """

    with patch.object(
        providers, "_fetch", return_value=html.encode("utf-8")
    ) as fetch:
        result = providers.DuckDuckGoResearchProvider().research(request)

    assert_request_identity(result, request)
    assert len(result.sources) == 1
    assert len(result.findings) == 1
    assert result.sources[0].url == "https://example.com/renewable"
    assert result.findings[0].source_url == result.sources[0].url
    assert "naturally replenished" in result.findings[0].statement

    requested_url = fetch.call_args.args[0]
    assert parse_qs(urlparse(requested_url).query)["q"] == [
        request.query
    ]
    assert_attribution(result)


def test_duckduckgo_rejects_unsafe_result_url():
    request = make_request()
    html = """
    <div class="result">
      <a class="result__a" href="http://127.0.0.1/private">
        Private resource
      </a>
      <div class="result__snippet">Private information.</div>
    </div>
    """

    with patch.object(
        providers, "_fetch", return_value=html.encode()
    ):
        result = providers.DuckDuckGoResearchProvider().research(request)

    assert_request_identity(result, request)
    assert result.sources == ()
    assert result.findings == ()


def test_duckduckgo_handles_empty_or_malformed_html():
    request = make_request()

    with patch.object(providers, "_fetch", return_value=b""):
        result = providers.DuckDuckGoResearchProvider().research(request)

    assert_request_identity(result, request)
    assert result.sources == ()
    assert result.findings == ()


def test_wikipedia_parses_article_and_attributes_finding():
    request = make_request()
    payload = {
        "query": {
            "search": [
                {
                    "title": "Renewable energy",
                    "snippet": "Energy from naturally replenished sources.",
                }
            ]
        }
    }

    with patch.object(providers, "_json", return_value=payload) as fetch:
        result = providers.WikipediaResearchProvider().research(request)

    expected_url = "https://en.wikipedia.org/wiki/Renewable_energy"

    assert_request_identity(result, request)
    assert len(result.sources) == 1
    assert len(result.findings) == 1
    assert result.sources[0].url == expected_url
    assert result.findings[0].source_url == expected_url
    assert_attribution(result)

    assert "srsearch" in fetch.call_args.args[0]


def test_wikipedia_skips_malformed_rows_and_empty_titles():
    request = make_request()
    payload = {
        "query": {
            "search": [
                None,
                "invalid",
                {"title": "", "snippet": "No title"},
            ]
        }
    }

    with patch.object(providers, "_json", return_value=payload):
        result = providers.WikipediaResearchProvider().research(request)

    assert_request_identity(result, request)
    assert result.sources == ()
    assert result.findings == ()


def test_wikipedia_handles_invalid_search_collection():
    request = make_request()

    with patch.object(
        providers, "_json", return_value={"query": {"search": "invalid"}}
    ):
        result = providers.WikipediaResearchProvider().research(request)

    assert_request_identity(result, request)
    assert result.sources == ()
    assert result.findings == ()


def test_gdelt_parses_article_and_attributes_finding():
    request = make_request()
    payload = {
        "articles": [
            {
                "url": "https://news.example.com/energy",
                "title": "Renewable energy investment increases",
                "domain": "news.example.com",
            }
        ]
    }

    with patch.object(providers, "_json", return_value=payload) as fetch:
        result = providers.GDELTResearchProvider().research(request)

    assert_request_identity(result, request)
    assert len(result.sources) == 1
    assert len(result.findings) == 1
    assert result.sources[0].url == payload["articles"][0]["url"]
    assert result.findings[0].source_url == result.sources[0].url
    assert result.findings[0].statement == payload["articles"][0]["title"]
    assert "query" in fetch.call_args.args[0]
    assert_attribution(result)


def test_gdelt_rejects_unsafe_article_urls():
    request = make_request()
    payload = {
        "articles": [
            {
                "url": "http://localhost/private",
                "title": "Unsafe article",
                "domain": "localhost",
            }
        ]
    }

    with patch.object(providers, "_json", return_value=payload):
        result = providers.GDELTResearchProvider().research(request)

    assert_request_identity(result, request)
    assert result.sources == ()
    assert result.findings == ()


def test_gdelt_skips_malformed_article_records():
    request = make_request()
    payload = {
        "articles": [
            None,
            "invalid",
            {"url": "https://example.com/no-title", "title": ""},
        ]
    }

    with patch.object(providers, "_json", return_value=payload):
        result = providers.GDELTResearchProvider().research(request)

    assert_request_identity(result, request)
    assert result.sources == ()
    assert result.findings == ()


def test_hackernews_parses_story_and_attributes_finding():
    request = make_request()
    payload = {
        "hits": [
            {
                "title": "Renewable energy technology discussion",
                "story_text": "A discussion about renewable energy.",
                "objectID": "12345",
                "url": "https://example.com/story",
            }
        ]
    }

    with patch.object(providers, "_json", return_value=payload) as fetch:
        result = providers.HackerNewsResearchProvider().research(request)

    assert_request_identity(result, request)
    assert len(result.sources) == 1
    assert len(result.findings) == 1
    assert result.sources[0].url == "https://example.com/story"
    assert result.findings[0].source_url == result.sources[0].url
    assert "discussion about renewable energy" in result.findings[0].statement
    assert "query" in fetch.call_args.args[0]
    assert_attribution(result)


def test_hackernews_uses_valid_story_id_when_url_is_unsafe():
    request = make_request()
    payload = {
        "hits": [
            {
                "title": "Technology discussion",
                "story_text": "Community discussion.",
                "objectID": "98765",
                "url": "http://127.0.0.1/private",
            }
        ]
    }

    with patch.object(providers, "_json", return_value=payload):
        result = providers.HackerNewsResearchProvider().research(request)

    expected_url = "https://news.ycombinator.com/item?id=98765"

    assert_request_identity(result, request)
    assert len(result.sources) == 1
    assert result.sources[0].url == expected_url
    assert result.findings[0].source_url == expected_url
    assert_attribution(result)


def test_hackernews_does_not_fabricate_source_without_valid_url_or_id():
    request = make_request()
    payload = {
        "hits": [
            {
                "title": "Unverifiable story",
                "story_text": "Some discussion.",
                "objectID": "not-numeric",
                "url": "javascript:alert(1)",
            }
        ]
    }

    with patch.object(providers, "_json", return_value=payload):
        result = providers.HackerNewsResearchProvider().research(request)

    assert_request_identity(result, request)
    assert result.sources == ()
    assert result.findings == ()


@pytest.mark.parametrize(
    ("provider_class", "response"),
    [
        (providers.WikipediaResearchProvider, {"query": {"search": []}}),
        (providers.GDELTResearchProvider, {"articles": []}),
        (providers.HackerNewsResearchProvider, {"hits": []}),
    ],
)
def test_json_providers_handle_empty_responses(provider_class, response):
    request = make_request()

    with patch.object(providers, "_json", return_value=response):
        result = provider_class().research(request)

    assert_request_identity(result, request)
    assert result.sources == ()
    assert result.findings == ()


def test_json_helper_rejects_malformed_json():
    with patch.object(providers, "_fetch", return_value=b"{invalid json"):
        with pytest.raises(ResearchProviderError):
            providers._json("https://example.com/search")


def test_json_helper_rejects_non_object_response():
    with patch.object(
        providers, "_fetch", return_value=json.dumps([]).encode()
    ):
        with pytest.raises(ResearchProviderError):
            providers._json("https://example.com/search")
