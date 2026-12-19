from __future__ import annotations

from app.assistant.whatsapp_app_adapter import WhatsAppAppAdapter
from app.universal_app_handler import AppHandlerError
from app.whatsapp.meta_cloud_provider import MetaWhatsAppCloudProvider
from app.whatsapp.provisioning_verifier import MetaWhatsAppIdentityProvisioningVerifier


def build_whatsapp_app_adapter(integration_service, graph_api_version: str):
    if integration_service is None:
        raise TypeError("Integration service is required.")
    if not isinstance(graph_api_version, str) or not graph_api_version.startswith("v"):
        raise ValueError("A valid Meta Graph API version is required.")

    def connection_and_payload(request):
        connections = integration_service.list_active_connections(
            provider="whatsapp_business",
            business_id=request.business_id,
            user_id=request.user_id,
            scope="messages.send",
        )
        matches = [
            item for item in connections
            if item.connection_id == request.connection_id
        ]
        if len(matches) != 1:
            raise AppHandlerError("Authorised WhatsApp connection unavailable.")
        connection = matches[0]
        payload = integration_service.read_secret_payload(
            connection.connection_id,
            business_id=request.business_id,
            user_id=request.user_id,
        )
        if (
            not isinstance(payload, dict)
            or not isinstance(payload.get("access_token"), str)
            or not isinstance(payload.get("waba_id"), str)
            or not isinstance(payload.get("phone_number_id"), str)
            or payload["waba_id"] != connection.external_account_id
            or not payload["waba_id"].isdigit()
            or not payload["phone_number_id"].isdigit()
        ):
            raise AppHandlerError("Stored WhatsApp account details are invalid.")
        return connection, payload

    def verified_account_id(request):
        _, payload = connection_and_payload(request)
        verifier = MetaWhatsAppIdentityProvisioningVerifier(
            access_token=payload["access_token"],
            graph_api_version=graph_api_version,
        )
        if not verifier.verify_assignment(
            business_id=request.business_id,
            provider="meta",
            assigned_identity=payload["phone_number_id"],
            provider_reference=payload["waba_id"],
        ):
            raise AppHandlerError("Meta could not verify this WhatsApp account.")
        return payload["phone_number_id"]

    def provider_factory(request):
        _, payload = connection_and_payload(request)
        return MetaWhatsAppCloudProvider(
            access_token=payload["access_token"],
            graph_api_version=graph_api_version,
        )

    return WhatsAppAppAdapter(
        provider_factory=provider_factory,
        verified_account_id=verified_account_id,
    )
