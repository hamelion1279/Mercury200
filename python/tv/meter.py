"""Background polling of the Mercury-200 meter."""

from __future__ import annotations

import datetime as dt
import threading
import time
from typing import Callable

from mercury200 import Mercury200Client
from mercury200.errors import MercuryError
from mercury200.transport import LoopbackTransport

from .config import Config
from .core import MeterState


def client_from_config(config: Config) -> Mercury200Client:
    """Build a client from the shell settings.

    ``meter_port == "демо"`` (or any failure to open the port) falls back to
    the virtual meter, so the shell always shows something sensible.
    """
    port = str(config.get("meter_port") or "демо")
    address = int(str(config.get("meter_address") or "266608"))
    baud = int(str(config.get("meter_baud") or "9600"))
    if port.lower() in ("демо", "demo", "simulate"):
        return Mercury200Client.virtual(net_address=address)
    return Mercury200Client.from_serial(port, net_address=address, baudrate=baud)


class MeterService(threading.Thread):
    """Polls the meter in a background thread and pushes state into the shell."""

    daemon = True

    def __init__(
        self,
        shell: object,
        client_factory: Callable[[], Mercury200Client] = lambda: Mercury200Client.virtual(),
        interval: float = 5.0,
    ) -> None:
        super().__init__(name="meter-poller", daemon=True)
        self.shell = shell
        self.client_factory = client_factory
        self.interval = interval
        self._stop_event = threading.Event()
        self.state = MeterState()

    # -- control --------------------------------------------------------
    def stop(self) -> None:
        self._stop_event.set()

    @property
    def stopped(self) -> bool:
        return self._stop_event.is_set()

    # -- polling --------------------------------------------------------
    def poll_once(self, client: Mercury200Client | None = None) -> MeterState:
        """Take one snapshot and merge it into the running state."""
        owns_client = client is None
        client = client or self.client_factory()
        try:
            snapshot = client.snapshot()
            instants = snapshot.instants
            info = snapshot.info
            state = MeterState(
                connected=snapshot.instants is not None,
                demo=isinstance(client.transport, LoopbackTransport),
                error=None if snapshot.instants else "нет ответа",
                voltage=instants.voltage if instants else None,
                current=instants.current if instants else None,
                power=instants.power if instants else None,
                tariffs=snapshot.energy.as_dict() if snapshot.energy else {},
                serial=info.serial if info else None,
                version=info.version if info else None,
                updated_at=dt.datetime.now(),
                polls=self.state.polls + 1,
            )
        except Exception as exc:  # the UI must never die because of the meter
            state = MeterState(
                connected=False,
                error=str(exc),
                updated_at=dt.datetime.now(),
                polls=self.state.polls + 1,
            )
        finally:
            if owns_client:
                client.close()

        self.state = state
        self.shell.set_meter(state)  # type: ignore[attr-defined]
        return state

    def run(self) -> None:  # pragma: no cover - threaded loop
        client = self.client_factory()
        while not self._stop_event.is_set():
            try:
                self.poll_once(client)
            except Exception:  # never let the poller kill the UI
                pass
            self._stop_event.wait(self.interval)
        client.close()
