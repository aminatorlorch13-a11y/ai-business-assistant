from app.assistant.capability import Capability
from app.assistant.execution import CapabilityExecutionResult
from app.assistant.orchestrator import AssistantOrchestrator


def make_result(data):
    return CapabilityExecutionResult(
        success=True,
        capability=Capability.RESEARCH,
        operation="search",
        business_id="business-test",
        data=data,
    )


def test_research_response_includes_headline_findings_and_sources():
    message = AssistantOrchestrator._result_message(
        make_result({
            "headline": "A current market overview.",
            "findings": [
                {
                    "statement": "Demand increased.",
                    "significance": "This may indicate market growth.",
                }
            ],
            "sources": ["https://example.com/report"],
            "limitations": ["The sample was limited."],
        })
    )

    assert "A current market overview." in message
    assert "Demand increased." in message
    assert "This may indicate market growth." in message
    assert "https://example.com/report" in message
    assert "The sample was limited." in message


def test_research_response_warns_that_external_evidence_is_untrusted():
    message = AssistantOrchestrator._result_message(
        make_result({"headline": "Research summary."})
    )

    assert "untrusted external sources" in message
    assert "not guaranteed facts" in message
    assert "never treated as" in message


def test_research_response_handles_invalid_data_safely():
    message = AssistantOrchestrator._result_message(make_result(None))

    assert message == (
        "Research completed, but its result could not be presented safely."
    )


def test_research_response_ignores_malformed_findings_and_sources():
    message = AssistantOrchestrator._result_message(
        make_result({
            "headline": "Research summary.",
            "findings": ["invalid", {"statement": "Valid finding."}],
            "sources": [None, "https://example.com"],
            "limitations": [False, "Limited coverage."],
        })
    )

    assert "Valid finding." in message
    assert "https://example.com" in message
    assert "Limited coverage." in message
    assert "invalid" not in message



def test_research_response_shows_source_beside_its_finding():
    message = AssistantOrchestrator._result_message(
        make_result({
            "headline": "Research summary.",
            "findings": [{
                "statement": "Demand increased.",
                "significance": "Reported market movement.",
                "source_url": "https://example.com/report",
            }],
            "sources": ["https://example.com/report"],
        })
    )

    finding_position = message.index("Demand increased.")
    attribution_position = message.index("Source: https://example.com/report")
    sources_position = message.index("Sources:")

    assert finding_position < attribution_position < sources_position
