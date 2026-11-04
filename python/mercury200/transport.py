"""Serial transport with proper framing, timeouts and retries."""

from __future__ import annotations

import time
from typing import Callable, Protocol

from .errors import MeterTimeout, TransportError

DEFAULT_BAUDRATE = 9600


class Transport(Protocol):
    """Anything able to exchange one request/response frame with a meter."""

    def communicate(
        self, request: bytes, expected_len: int, timeout: float | None = None
    ) -> bytes:
        """Send ``request`` and return a frame of exactly ``expected_len`` bytes."""

    def close(self) -> None: ...


class SerialTransport:
    """Talk to a real meter over a serial port (RS-485/TTL converter).

    Unlike the Go version this keeps the port open between calls, reads until
    the whole frame has arrived (or the deadline hits) and raises typed
    exceptions instead of calling ``log.Fatal``.
    """

    def __init__(
        self,
        port: str,
        baudrate: int = DEFAULT_BAUDRATE,
        timeout: float = 2.0,
        retries: int = 3,
        opener: Callable[..., object] | None = None,
    ) -> None:
        """
        opener: factory used to create the port object (injectable for tests).
        """
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.retries = retries
        self._opener = opener
        self._serial = None

    # -- lifecycle ------------------------------------------------------
    def _ensure_open(self) -> object:
        if self._serial is None:
            if self._opener is not None:
                self._serial = self._opener()
            else:
                import serial  # imported lazily: pyserial is only needed on real hardware

                try:
                    self._serial = serial.Serial(
                        port=self.port,
                        baudrate=self.baudrate,
                        parity=serial.PARITY_NONE,
                        stopbits=serial.STOPBITS_ONE,
                        bytesize=serial.EIGHTBITS,
                        timeout=self.timeout,
                    )
                except Exception as exc:  # pragma: no cover - hardware dependent
                    raise TransportError("cannot open %s: %s" % (self.port, exc)) from exc
        return self._serial

    def close(self) -> None:
        if self._serial is not None:
            try:
                self._serial.close()  # type: ignore[attr-defined]
            finally:
                self._serial = None

    def __enter__(self) -> "SerialTransport":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- i/o ------------------------------------------------------------
    def _read_exactly(self, handle: object, size: int, deadline: float) -> bytes:
        buf = bytearray()
        while len(buf) < size:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            handle.timeout = remaining  # type: ignore[attr-defined]
            chunk = handle.read(size - len(buf))  # type: ignore[attr-defined]
            if not chunk:
                break
            buf.extend(chunk)
        if len(buf) != size:
            raise MeterTimeout(
                "read %d of %d bytes in %.1fs" % (len(buf), size, self.timeout)
            )
        return bytes(buf)

    def communicate(
        self, request: bytes, expected_len: int, timeout: float | None = None
    ) -> bytes:
        timeout = self.timeout if timeout is None else timeout
        attempts = max(1, self.retries)
        last_error: Exception | None = None

        for attempt in range(attempts):
            try:
                handle = self._ensure_open()
                handle.reset_input_buffer()  # type: ignore[attr-defined]
                handle.write(request)  # type: ignore[attr-defined]
                handle.flush()  # type: ignore[attr-defined]
                return self._read_exactly(handle, expected_len, time.monotonic() + timeout)
            except MeterTimeout as exc:
                last_error = exc
            except Exception as exc:  # a broken link: drop it and retry once more
                last_error = exc
                self.close()
            # brief pause so the meter can finish answering the previous frame
            time.sleep(0.05 * (attempt + 1))

        raise MeterTimeout(
            "no answer after %d attempt(s): %s" % (attempts, last_error)
        ) from last_error


class TcpTransport:
    """Talk to a meter behind an RS-485 -> Ethernet/Wi-Fi gateway.

    Handy when the TV (or a Raspberry Pi) has no serial port at all: the meter
    hangs on a cheap converter and the shell reaches it over the network.
    """

    def __init__(
        self, host: str, port: int = 23, timeout: float = 2.0, retries: int = 3
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.retries = retries
        self._socket = None

    def _ensure_open(self):
        import socket

        if self._socket is None:
            try:
                self._socket = socket.create_connection(
                    (self.host, self.port), timeout=self.timeout
                )
            except OSError as exc:
                raise TransportError(
                    "cannot connect to %s:%d: %s" % (self.host, self.port, exc)
                ) from exc
        return self._socket

    def communicate(
        self, request: bytes, expected_len: int, timeout: float | None = None
    ) -> bytes:
        import socket

        timeout = self.timeout if timeout is None else timeout
        last_error: Exception | None = None
        for attempt in range(max(1, self.retries)):
            try:
                sock = self._ensure_open()
                sock.settimeout(timeout)
                sock.sendall(request)
                buf = bytearray()
                deadline = time.monotonic() + timeout
                while len(buf) < expected_len:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise MeterTimeout(
                            "read %d of %d bytes" % (len(buf), expected_len)
                        )
                    sock.settimeout(remaining)
                    chunk = sock.recv(expected_len - len(buf))
                    if not chunk:
                        raise MeterTimeout("gateway closed the connection")
                    buf.extend(chunk)
                return bytes(buf)
            except (MeterTimeout, socket.error, TransportError) as exc:
                last_error = exc
                self.close()
        raise MeterTimeout("no answer from %s:%d: %s" % (self.host, self.port, last_error))

    def close(self) -> None:
        if self._socket is not None:
            try:
                self._socket.close()
            finally:
                self._socket = None


class LoopbackTransport:
    """In-process transport talking to a :class:`~mercury200.simulator.VirtualMeter`.

    Used by the tests, by the demo mode of the TV shell and by anyone who wants
    to play with the protocol without hardware attached.
    """

    def __init__(self, meter: object, latency: float = 0.0) -> None:
        self._meter = meter
        self.latency = latency
        self.closed = False

    def communicate(
        self, request: bytes, expected_len: int, timeout: float | None = None
    ) -> bytes:
        if self.closed:
            raise TransportError("transport is closed")
        if self.latency:
            time.sleep(self.latency)
        answer = self._meter.handle_request(request)  # type: ignore[attr-defined]
        if len(answer) != expected_len:
            raise MeterTimeout(
                "virtual meter answered %d bytes, expected %d"
                % (len(answer), expected_len)
            )
        return answer

    def close(self) -> None:
        self.closed = True
