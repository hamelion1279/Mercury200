"""Exception types raised by the mercury200 package."""

from __future__ import annotations


class MercuryError(Exception):
    """Base class for every error raised by this package."""


class TransportError(MercuryError):
    """The meter could not be reached over the serial line."""


class MeterTimeout(TransportError):
    """The meter did not answer within the configured timeout."""


class CRCError(MercuryError):
    """A frame arrived with a broken CRC-16 checksum."""


class UnexpectedResponse(MercuryError):
    """The answer does not match the request (address, command or length)."""


class ValidationError(MercuryError):
    """A value supplied by the caller is out of range for the meter."""


class CommandError(MercuryError):
    """The meter refused the command (access level, password, busy)."""
