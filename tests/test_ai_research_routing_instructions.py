from app.ai.groq_provider import GroqHTTPProvider
from app.ai.openai_provider import OpenAIHTTPProvider
from app.ai.capability_response_parser import AICapabilityResponseParser
from app.assistant.capability import Capability


def test_both_providers_define_research_routing_contract():
    for instructions in (
        OpenAIHTTPProvider.SYSTEM_INSTRUCTIONS,
        GroqHTTPProvider.SYSTEM_INSTRUCTIONS,
    ):
        assert "RESEARCH ROUTING RULES:" in instructions
        assert 'capability: "research"' in instructions
        assert 'operation: "search"' in instructions
        assert '"category": "general"' in instructions
        assert "ordinary conversation" in instructions
        assert "role, entitlement, tenant, and safety checks" in instructions
        assert "Never infer, grant, or bypass permissions" in instructions


def test_parser_accepts_research_proposal():
    result = AICapabilityResponseParser().parse({
        "response": None,
        "capability_requests": [{
            "capability": "research",
            "operation": "search",
            "arguments": {
                "query": "latest market developments",
                "category": "general",
            },
            "reason": "Current external information is required.",
            "reversible": True,
        }],
    })
    request = result.capability_requests[0]
    assert request.capability is Capability.RESEARCH
    assert request.operation == "search"
    assert request.arguments["category"] == "general"


def test_ordinary_conversation_needs_no_research_proposal():
    result = AICapabilityResponseParser().parse({
        "response": "Here is a general explanation.",
        "capability_requests": [],
    })
    assert result.response == "Here is a general explanation."
    assert result.capability_requests == ()
