from __future__ import annotations

from app.assistant.capability import Capability
from app.assistant.capability_handlers import ForgeCapabilityHandlers
from app.forge.job_store import ForgeJobStore
from app.assistant.capability_handlers import MemoryCapabilityHandlers
from app.assistant.capability_router import CapabilityRouter
from app.assistant.inventio_capability_handlers import InventioCapabilityHandlers
from app.memory.scoped_service import ScopedMemoryService
from app.assistant.gmail_capability_handlers import GmailCapabilityHandlers
from app.assistant.owner_profile_capability_handlers import OwnerProfileCapabilityHandlers
from app.assistant.weather_capability_handlers import WeatherCapabilityHandlers
from app.owner.repository import SQLiteOwnerLifestyleRepository


def build_capability_router(
    memory_service: ScopedMemoryService,
    forge_job_store: ForgeJobStore | None = None,
    gmail_integration_service=None,
    research_handler=None,
    owner_profile_repository: SQLiteOwnerLifestyleRepository | None = None,
    weather_context_service=None,
    app_action_handler=None,
    inventio_evidence_repository=None,
    inventio_investigation_repository=None,
    inventio_business_repository=None,
    inventio_research_provider=None,
) -> CapabilityRouter:
    """Build the closed-world production capability registry."""

    handlers = MemoryCapabilityHandlers(memory_service)

    registered_handlers = {
            Capability.MEMORY: {
                "save": handlers.save,
                "get": handlers.get,
                "list": handlers.list,
                "delete": handlers.delete,
            },
        }
    if owner_profile_repository is not None:
        owner_profile = OwnerProfileCapabilityHandlers(owner_profile_repository)
        registered_handlers.setdefault(Capability.MEMORY, {})[
            "set_preferred_form_of_address"
        ] = owner_profile.set_preferred_form_of_address
    if forge_job_store is not None:
        forge = ForgeCapabilityHandlers(forge_job_store)
        registered_handlers[Capability.FORGE] = {
            "submit_job": forge.submit_job,
            "get_job": forge.get_job,
            "list_jobs": forge.list_jobs,
        }
    if gmail_integration_service is not None:
        gmail = GmailCapabilityHandlers(gmail_integration_service)
        registered_handlers[Capability.COMMUNICATION] = {
            "gmail_search": gmail.search,
            "gmail_read": gmail.read,
        "gmail_send": gmail.send,
        }
    if app_action_handler is not None:
        registered_handlers[Capability.APP] = {
            "whatsapp_send_message": app_action_handler,
        }

    if research_handler is not None:
        registered_handlers[Capability.RESEARCH] = {
            "search": research_handler.search,
        }
    if weather_context_service is not None:
        weather = WeatherCapabilityHandlers(weather_context_service)
        registered_handlers[Capability.WEATHER] = {
            "current": weather.current,
        }

    if inventio_evidence_repository is not None:
        inventio = InventioCapabilityHandlers(
            evidence_repository=inventio_evidence_repository,
            investigation_repository=inventio_investigation_repository,
            business_repository=inventio_business_repository,
            research_provider=inventio_research_provider,
        )
        registered_handlers[Capability.INVENTIO] = {
            "verify_evidence_integrity": inventio.verify_evidence_integrity,
            "research": inventio.research,
        }

    return CapabilityRouter(
        handlers=registered_handlers
    )
