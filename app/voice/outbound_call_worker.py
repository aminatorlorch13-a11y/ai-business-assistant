from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any

from app.persistence.telephony_repository import SQLiteTelephonyRepository

logger = logging.getLogger(__name__)


class OutboundCallDispatchWorker:
    """Dispatch durable outbound calls through an explicitly configured provider."""

    def __init__(
        self,
        *,
        repository: SQLiteTelephonyRepository,
        provider_dispatch: Callable[[Mapping[str, Any]], str],
        worker_id: str,
        lease_seconds: int = 90,
        poll_interval: float = 2.0,
    ) -> None:
        if not callable(provider_dispatch):
            raise TypeError("A real provider dispatch callable is required.")
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise ValueError("worker_id is required.")
        if isinstance(poll_interval, bool) or not isinstance(poll_interval, (int, float)) or poll_interval <= 0:
            raise ValueError("poll_interval must be positive.")

        self.repository = repository
        self.provider_dispatch = provider_dispatch
        self.worker_id = worker_id.strip()
        self.lease_seconds = lease_seconds
        self.poll_interval = float(poll_interval)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def run_once(self) -> bool:
        self.repository.recover_expired_call_dispatches()
        call = self.repository.claim_next_call_for_dispatch(
            worker_id=self.worker_id,
            lease_seconds=self.lease_seconds,
        )
        if call is None:
            return False

        call_id = str(call["call_session_id"])
        claim_token = str(call["dispatch_claim_token"])

        if not self.repository.mark_call_dispatch_started(
            call_session_id=call_id,
            claim_token=claim_token,
        ):
            return True

        try:
            provider_call_id = self.provider_dispatch(call)
            if not isinstance(provider_call_id, str) or not provider_call_id.strip():
                raise RuntimeError("Provider returned no call identifier.")

            attached = self.repository.attach_provider_call(
                call_session_id=call_id,
                provider_call_id=provider_call_id.strip(),
                claim_token=claim_token,
            )
            if not attached:
                logger.error(
                    "Provider accepted call %s but its identifier could not be attached; "
                    "the call requires reconciliation.",
                    call_id,
                )
        except Exception:
            # The provider request may have reached the provider. Never redial
            # automatically after an uncertain result.
            logger.exception(
                "Outbound call dispatch outcome is uncertain for session %s.",
                call_id,
            )
        return True

    def start(self) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return False
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            name=f"amination-telephone-{self.worker_id}",
            daemon=True,
        )
        self._thread.start()
        return True

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                worked = self.run_once()
            except Exception:
                logger.exception("Outbound telephone worker iteration failed.")
                worked = False
            if not worked:
                self._stop.wait(self.poll_interval)
