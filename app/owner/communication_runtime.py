from __future__ import annotations

import logging
import os
import signal
import threading

os.environ["AMINATION_COMMUNICATION_WORKER_MODE"] = "external"

from app.web.application import create_app


def main() -> int:
    logging.basicConfig(
        level=os.getenv("AMINATION_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    app = create_app()
    worker = app.extensions.get("assistant_communication_worker")

    if worker is None:
        raise RuntimeError(
            "Communication worker unavailable: configure a real WhatsApp "
            "provider and authorized communication service first."
        )

    stopping = threading.Event()

    def request_stop(signum, frame):
        logging.getLogger(__name__).info(
            "Shutdown signal received: %s", signum
        )
        stopping.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    if not worker.start():
        raise RuntimeError("Communication worker could not be started.")

    logging.getLogger(__name__).info(
        "Amination communication process is running independently."
    )

    try:
        stopping.wait()
    finally:
        worker.stop()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
