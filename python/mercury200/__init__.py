"""Mercury-200.02 electricity meter: protocol implementation in Python.

    >>> from mercury200 import Mercury200Client
    >>> client = Mercury200Client.virtual()
    >>> round(client.get_instants().voltage, 1) > 200
    True

Real hardware::

    client = Mercury200Client.from_serial("/dev/ttyUSB0", net_address=266608)
    print(client.get_energy_from_reset().t1)
"""

from __future__ import annotations

from .client import DEFAULT_NET_ADDRESS, Mercury200Client
from .errors import (
    CRCError,
    CommandError,
    MercuryError,
    MeterTimeout,
    TransportError,
    UnexpectedResponse,
    ValidationError,
)
from .types import (
    DisplayIntervals,
    Energy,
    Instants,
    MeterInfo,
    MeterTime,
    Snapshot,
    TariffsDisplayOptions,
)

__version__ = "1.0.0"

__all__ = [
    "Mercury200Client",
    "DEFAULT_NET_ADDRESS",
    "MercuryError",
    "TransportError",
    "MeterTimeout",
    "CRCError",
    "UnexpectedResponse",
    "ValidationError",
    "CommandError",
    "Energy",
    "Instants",
    "DisplayIntervals",
    "TariffsDisplayOptions",
    "MeterTime",
    "MeterInfo",
    "Snapshot",
    "__version__",
]
