from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.request
from collections.abc import Mapping
from urllib.parse import urlsplit


_E164 = re.compile(r"^\+[1-9][0-9]{7,14}$")
_API_URL = "https://api.telnyx.com/v2/calls"


class TelnyxVoiceProviderError(RuntimeError):
    """A Telnyx call could not be safely created."""


class TelnyxVoiceProvider:
    def __init__(
        self,
        *,
        api_key: str,
        connection_id: str,
        webhook_url: str,
        timeout: float = 15.0,
    ) -> None:
        self.api_key = self._required(api_key, "TELNYX_API_KEY")
        self.connection_id = self._required(
            connection_id, "TELNYX_CONNECTION_ID"
        )
        self.webhook_url = self._validate_webhook_url(webhook_url)

        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise ValueError("timeout must be a positive number.")
        if timeout <= 0 or timeout > 60:
            raise ValueError("timeout must be between 0 and 60 seconds.")
        self.timeout = float(timeout)

    @staticmethod
    def _required(value: str, name: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} is required.")
        return value.strip()

    @classmethod
    def _validate_webhook_url(cls, value: str) -> str:
        url = cls._required(value, "TELNYX_WEBHOOK_URL")
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.username
            or parts.password
            or parts.fragment
        ):
            raise ValueError(
                "TELNYX_WEBHOOK_URL must be a valid public HTTPS URL."
            )
        return url

    @classmethod
    def from_environment(cls) -> "TelnyxVoiceProvider":
        return cls(
            api_key=os.getenv("TELNYX_API_KEY", ""),
            connection_id=os.getenv("TELNYX_CONNECTION_ID", ""),
            webhook_url=os.getenv("TELNYX_WEBHOOK_URL", ""),
        )

    def __call__(self, call: Mapping[str, object]) -> str:
        if not isinstance(call, Mapping):
            raise TypeError("Call dispatch data must be a mapping.")

        if call.get("provider") != "telnyx":
            raise TelnyxVoiceProviderError("Call is not assigned to Telnyx.")

        call_session_id = call.get("call_session_id")
        source = call.get("source_number_e164")
        destination = call.get("destination_number_e164")

        if not isinstance(call_session_id, str) or not call_session_id.strip():
            raise TelnyxVoiceProviderError("Call session identity is missing.")
        if not isinstance(source, str) or not _E164.fullmatch(source):
            raise TelnyxVoiceProviderError("Registered caller number is invalid.")
        if not isinstance(destination, str) or not _E164.fullmatch(destination):
            raise TelnyxVoiceProviderError("Owner destination number is invalid.")

        client_state = base64.b64encode(
            call_session_id.encode("utf-8")
        ).decode("ascii")

        payload = {
            "connection_id": self.connection_id,
            "from": source,
            "to": destination,
            "webhook_url": self.webhook_url,
            "webhook_url_method": "POST",
            "client_state": client_state,
        }
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")

        request = urllib.request.Request(
            _API_URL,
            data=body,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )

        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                if response.status < 200 or response.status >= 300:
                    raise TelnyxVoiceProviderError(
                        f"Telnyx rejected the call request (HTTP {response.status})."
                    )
                result = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise TelnyxVoiceProviderError(
                f"Telnyx rejected the call request (HTTP {exc.code})."
            ) from None
        except urllib.error.URLError:
            raise TelnyxVoiceProviderError(
                "Telnyx call request outcome is uncertain because the connection failed."
            ) from None
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise TelnyxVoiceProviderError(
                "Telnyx returned an invalid call response."
            ) from None

        data = result.get("data") if isinstance(result, dict) else None
        provider_call_id = (
            data.get("call_control_id") if isinstance(data, dict) else None
        )
        if not isinstance(provider_call_id, str) or not provider_call_id.strip():
            raise TelnyxVoiceProviderError(
                "Telnyx response did not contain a call-control ID."
            )

        return provider_call_id.strip()
