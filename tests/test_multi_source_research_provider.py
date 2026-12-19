import pytest

from app.research.errors import ResearchProviderUnavailable
from app.research.multi_source_provider import MultiSourceResearchProvider
from app.research.provider import ResearchProvider
from app.research.request import ResearchRequest
from app.research.result import ResearchFinding, ResearchResult, ResearchSource


class ResultProvider(ResearchProvider):
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = 0

    def research(self, request):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.result


def make_result(request, *, url, title, statement):
    return ResearchResult(
        business_id=request.business_id,
        query=request.query,
        summary="Provider result",
        findings=(
            ResearchFinding(
                statement=statement,
                significance="Test evidence",
            ),
        ),
        sources=(
            ResearchSource(
                title=title,
                url=url,
                publisher="example.test",
                retrieved_at="2026-11-18T00:00:00+00:00",
            ),
        ),
        limitations=(),
    )


def make_request():
    return ResearchRequest(
        business_id="business-1",
        query="renewable energy",
        category="general",
    )


def test_aggregator_merges_results_from_multiple_providers():
    request = make_request()
    first = ResultProvider(make_result(
        request,
        url="https://example.com/one",
        title="First source",
        statement="First finding",
    ))
    second = ResultProvider(make_result(
        request,
        url="https://another.example/two",
        title="Second source",
        statement="Second finding",
    ))

    result = MultiSourceResearchProvider([first, second]).research(request)

    assert len(result.sources) == 2
    assert len(result.findings) == 2
    assert "2/2 providers" in result.summary
    assert first.calls == 1
    assert second.calls == 1


def test_aggregator_deduplicates_urls_and_findings():
    request = make_request()
    first = ResultProvider(make_result(
        request,
        url="https://example.com/article/",
        title="First title",
        statement="The same finding",
    ))
    second = ResultProvider(make_result(
        request,
        url="https://example.com/article",
        title="Duplicate title",
        statement="  THE SAME FINDING ",
    ))

    result = MultiSourceResearchProvider([first, second]).research(request)

    assert len(result.sources) == 1
    assert len(result.findings) == 1
    assert any("duplicate URL" in item for item in result.limitations)


def test_partial_provider_failure_preserves_successful_results():
    request = make_request()
    working = ResultProvider(make_result(
        request,
        url="https://example.com/working",
        title="Working source",
        statement="Working finding",
    ))
    unavailable = ResultProvider(error=TimeoutError())

    result = MultiSourceResearchProvider([working, unavailable]).research(request)

    assert len(result.sources) == 1
    assert len(result.findings) == 1
    assert "1/2 providers" in result.summary
    assert any("TimeoutError" in item for item in result.limitations)


def test_all_provider_failures_raise_unavailable():
    provider = MultiSourceResearchProvider([
        ResultProvider(error=TimeoutError()),
        ResultProvider(error=ConnectionError()),
    ])

    with pytest.raises(ResearchProviderUnavailable):
        provider.research(make_request())


def test_provider_result_for_wrong_business_is_not_accepted():
    request = make_request()
    wrong = ResearchResult(
        business_id="another-business",
        query=request.query,
        summary="Wrong tenant",
        findings=(),
        sources=(),
        limitations=(),
    )
    provider = ResultProvider(result=wrong)

    with pytest.raises(ResearchProviderUnavailable):
        MultiSourceResearchProvider([provider]).research(request)


def test_empty_provider_list_is_rejected():
    with pytest.raises(TypeError):
        MultiSourceResearchProvider([])
