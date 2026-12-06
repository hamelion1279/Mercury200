"""
Host-side driver for TERC-16 SPI Protocol v2.0 (register-mapped SPI slave).

Two transports are provided:

* ``CxxrtlSpiTransport`` — talks to the Yosys CXXRTL cycle-accurate RTL model
  of ``terc16_spi_regs`` (``build_hw/libterc16_spi.so``). This is simulation
  of the synthesised RTL at pin level, NOT physical hardware.
* ``SpidevTransport`` — talks to a real board through Linux ``spidev``
  (e.g. Raspberry Pi GPIO SPI -> iCEBreaker PMOD1A). Requires the ``spidev``
  Python package on the Pi and a programmed bitstream. Not usable in CI.

Register map and protocol: ``ternary_fpga_lab/docs/SPI_PROTOCOL.md``.
"""
from __future__ import annotations

import ctypes
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Protocol, Sequence

from ternary_fpga_lab.sim.fpga_driver import (
    TRIT_CONTRADICTION,
    TRIT_FALSE,
    TRIT_TRUE,
    TRIT_UNKNOWN,
    pack_rule_word,
)

# ---------------------------------------------------------------------------
# Register map (Protocol v2.0)
# ---------------------------------------------------------------------------
REG_ID0 = 0x00
REG_ID1 = 0x01
REG_VERSION = 0x02
REG_STATUS = 0x03
REG_CONTROL = 0x04
REG_QUERY_IDX = 0x05
REG_QUERY_STATE = 0x06
REG_CYCLES_LO = 0x07
REG_CYCLES_HI = 0x08
REG_SWEEPS = 0x09
REG_CONTRA_LO = 0x0A
REG_CONTRA_HI = 0x0B
REG_UNKNOWN_LO = 0x0C
REG_UNKNOWN_HI = 0x0D
REG_ERR_FLAGS = 0x0E
REG_SCRATCH = 0x0F
REG_STATES0 = 0x10  # 0x10..0x13 burst: nodes 0..15, 2 bits each
REG_ASSERT = 0x20
REG_RULE_IDX = 0x28
REG_RULE_W0 = 0x29
REG_RULE_W1 = 0x2A
REG_RULE_W2 = 0x2B
REG_RULE_CTRL = 0x2C

CTRL_CLEAR_ALL = 0x01
CTRL_CLEAR_FACTS = 0x02
CTRL_RUN = 0x03
CTRL_SOFT_RESET = 0x04

STATUS_BUSY = 0x01
STATUS_FIXED_POINT = 0x02
STATUS_ANY_CONTRA = 0x04
STATUS_HAS_ERROR = 0x10

ERR_BAD_CMD = 0x01
ERR_BAD_RULE = 0x02
ERR_BAD_FACT = 0x04
ERR_BUSY_WRITE = 0x08
ERR_FRAMING = 0x10

EXPECTED_ID = (0x54, 0x43)  # 'T', 'C'
EXPECTED_VERSION = 0x20


class SpiTransport(Protocol):
    def xfer(self, tx: bytes) -> bytes:
        """Full-duplex SPI transfer; returns len(tx) MISO bytes."""
        ...


class CxxrtlSpiTransport:
    """Pin-level transport over the CXXRTL RTL model (simulation only)."""

    def __init__(self, so_path: str | Path, vcd_trace_path: Optional[str] = None):
        self.lib = ctypes.CDLL(str(so_path))
        self.lib.spi_create.argtypes = [ctypes.c_char_p]
        self.lib.spi_create.restype = ctypes.c_void_p
        self.lib.spi_destroy.argtypes = [ctypes.c_void_p]
        self.lib.spi_save_vcd.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        self.lib.spi_idle.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self.lib.spi_set_rst.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self.lib.spi_xfer.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint8),
            ctypes.POINTER(ctypes.c_uint8),
            ctypes.c_uint32,
        ]
        self.lib.spi_xfer.restype = ctypes.c_uint32
        self.lib.spi_send_partial.argtypes = [ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint32]
        for name in ("spi_get_busy", "spi_get_fixed_point", "spi_get_any_contra"):
            fn = getattr(self.lib, name)
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = ctypes.c_uint32

        self._vcd_path = vcd_trace_path
        vcd_arg = vcd_trace_path.encode() if vcd_trace_path else b""
        self.handle = self.lib.spi_create(vcd_arg)
        self.lib.spi_idle(self.handle, 64)  # let power-on rule-RAM clear finish

    def xfer(self, tx: bytes) -> bytes:
        tx_buf = (ctypes.c_uint8 * len(tx)).from_buffer_copy(tx)
        rx_buf = (ctypes.c_uint8 * len(tx))()
        self.lib.spi_xfer(self.handle, tx_buf, rx_buf, len(tx))
        return bytes(rx_buf)

    def send_partial(self, byte: int, nbits: int) -> None:
        self.lib.spi_send_partial(self.handle, byte & 0xFF, nbits)

    def idle(self, cycles: int = 64) -> None:
        self.lib.spi_idle(self.handle, cycles)

    def close(self) -> None:
        if getattr(self, "handle", None):
            if self._vcd_path:
                self.lib.spi_save_vcd(self.handle, self._vcd_path.encode())
            self.lib.spi_destroy(self.handle)
            self.handle = None

    def __del__(self):  # pragma: no cover
        try:
            self.close()
        except Exception:
            pass


class SpidevTransport:
    """Real-hardware transport via Linux spidev (Raspberry Pi etc.).

    Wiring and limits: docs/HARDWARE_BRINGUP.md. SCK must stay within
    f_SCK <= f_CLK/12 (default 1 MHz is safe for a 12 MHz board clock).
    """

    def __init__(self, device: str = "/dev/spidev0.0", speed_hz: int = 1_000_000, mode: int = 0):
        try:
            import spidev  # type: ignore
        except ImportError as exc:  # pragma: no cover - hardware only
            raise RuntimeError(
                "spidev package is required on the SPI host (pip install spidev)"
            ) from exc
        self._spi = spidev.SpiDev()
        self._spi.open_path(device)
        self._spi.mode = mode
        self._spi.max_speed_hz = speed_hz
        self._spi.bits_per_word = 8

    def xfer(self, tx: bytes) -> bytes:  # pragma: no cover - hardware only
        return bytes(self._spi.xfer2(list(tx)))

    def close(self) -> None:  # pragma: no cover - hardware only
        self._spi.close()


@dataclass
class SpiSnapshot:
    states: Dict[int, int]
    contradiction_nodes: List[int]
    unknown_nodes: List[int]
    any_contradiction: bool
    fixed_point: bool
    hw_clk_cycles: int
    sweep_passes: int
    status: int


class Terc16SpiDevice:
    """Register-level host API used by both simulation tests and real boards."""

    def __init__(self, transport: SpiTransport):
        self.t = transport

    # -- raw register access -------------------------------------------------
    def read_regs(self, addr: int, count: int) -> bytes:
        """Burst read. rx[0] is STATUS (header response); data follows."""
        rx = self.t.xfer(bytes([0x80 | (addr & 0x7F)]) + bytes(count))
        return rx[1:]

    def write_regs(self, addr: int, data: Sequence[int]) -> int:
        """Burst write with auto-increment. Returns final STATUS byte seen."""
        rx = self.t.xfer(bytes([addr & 0x7F]) + bytes(b & 0xFF for b in data))
        return rx[-1] if rx else 0

    def read_reg(self, addr: int) -> int:
        return self.read_regs(addr, 1)[0]

    def write_reg(self, addr: int, value: int) -> int:
        return self.write_regs(addr, [value])

    # -- identity / health ----------------------------------------------------
    def check_id(self) -> bool:
        got = self.read_regs(REG_ID0, 3)
        return (got[0], got[1]) == EXPECTED_ID and got[2] == EXPECTED_VERSION

    def status(self) -> int:
        # STATUS is also returned as the header-response byte of any frame.
        return self.t.xfer(bytes([0x80 | REG_STATUS, 0x00]))[0]

    def error_flags(self) -> int:
        return self.read_reg(REG_ERR_FLAGS)

    def clear_errors(self, mask: int = 0x1F) -> None:
        self.write_reg(REG_ERR_FLAGS, mask)  # write-1-to-clear

    def wait_not_busy(self, max_polls: int = 10000, poll_sleep_s: float = 0.0) -> int:
        """Poll STATUS until BUSY=0. In simulation each poll costs SPI cycles,
        so this also advances the simulated clock. Returns final STATUS."""
        for _ in range(max_polls):
            st = self.status()
            if not (st & STATUS_BUSY):
                return st
            if poll_sleep_s:
                time.sleep(poll_sleep_s)
        raise TimeoutError("TERC-16 core stayed BUSY (check clock / reset / RUN state)")

    # -- core commands ---------------------------------------------------------
    def _control(self, code: int) -> None:
        self.write_reg(REG_CONTROL, code)

    def clear_all(self) -> None:
        self.wait_not_busy()
        self._control(CTRL_CLEAR_ALL)
        self.wait_not_busy()

    def clear_facts(self) -> None:
        self.wait_not_busy()
        self._control(CTRL_CLEAR_FACTS)
        self.wait_not_busy()

    def soft_reset(self) -> None:
        self._control(CTRL_SOFT_RESET)
        self.wait_not_busy()

    def run(self) -> None:
        self.wait_not_busy()
        self._control(CTRL_RUN)
        # Caller decides when to poll; snapshot() waits for completion.

    # -- rules & facts ---------------------------------------------------------
    def load_rule(
        self,
        rule_idx: int,
        src1: int,
        src1_is_true: bool,
        dst: int,
        dst_is_true: bool,
        src2: Optional[int] = None,
        src2_is_true: bool = True,
    ) -> None:
        """Load one rule slot. 4-byte burst ending in RULE_CTRL auto-commits."""
        if not 0 <= rule_idx <= 31:
            raise ValueError("rule_idx must be 0..31 (BRAM rule table size)")
        word = pack_rule_word(
            src1=src1,
            src1_pol_neg=not src1_is_true,
            dst=dst,
            dst_is_true=dst_is_true,
            use_src2=(src2 is not None),
            src2=(src2 if src2 is not None else 0),
            src2_pol_neg=(not src2_is_true),
            valid=True,
        )
        self.wait_not_busy()
        self.write_reg(REG_RULE_IDX, rule_idx)
        # Auto-increment burst: W0, W1, W2, RULE_CTRL(=commit).
        self.write_regs(REG_RULE_W0, [word & 0xFF, (word >> 8) & 0xFF, (word >> 16) & 0x3, 0x01])
        errs = self.error_flags()
        if errs:
            raise RuntimeError(f"LOAD_RULE rejected by hardware, ERR_FLAGS=0x{errs:02X}")

    def assert_fact(self, node: int, is_true: bool) -> None:
        if not 0 <= node <= 15:
            raise ValueError("node must be 0..15")
        trit = TRIT_TRUE if is_true else TRIT_FALSE
        self.wait_not_busy()
        self.write_reg(REG_ASSERT, (trit << 4) | node)
        errs = self.error_flags()
        if errs & ERR_BAD_FACT:
            raise RuntimeError(f"ASSERT rejected by hardware, ERR_FLAGS=0x{errs:02X}")

    def assert_trit(self, node: int, trit: int) -> None:
        """Raw assert used by tests (e.g. invalid-trit error path)."""
        self.write_reg(REG_ASSERT, ((trit & 0x3) << 4) | (node & 0xF))

    # -- results -----------------------------------------------------------------
    def query(self, node: int) -> int:
        self.write_reg(REG_QUERY_IDX, node & 0xF)
        return self.read_reg(REG_QUERY_STATE) & 0x3

    def snapshot(self) -> SpiSnapshot:
        st = self.wait_not_busy()
        raw_states = self.read_regs(REG_STATES0, 4)
        flat = int.from_bytes(raw_states, "little")
        contra = self.read_regs(REG_CONTRA_LO, 2)
        unknown = self.read_regs(REG_UNKNOWN_LO, 2)
        contra_mask = contra[0] | (contra[1] << 8)
        unknown_mask = unknown[0] | (unknown[1] << 8)
        cycles = self.read_reg(REG_CYCLES_LO) | ((self.read_reg(REG_CYCLES_HI) & 0xF) << 8)
        sweeps = self.read_reg(REG_SWEEPS) & 0x3F
        states = {i: (flat >> (2 * i)) & 0x3 for i in range(16)}
        return SpiSnapshot(
            states=states,
            contradiction_nodes=[i for i in range(16) if (contra_mask >> i) & 1],
            unknown_nodes=[i for i in range(16) if (unknown_mask >> i) & 1],
            any_contradiction=bool(contra_mask),
            fixed_point=bool(st & STATUS_FIXED_POINT),
            hw_clk_cycles=cycles,
            sweep_passes=sweeps,
            status=st,
        )


__all__ = [
    "CxxrtlSpiTransport",
    "SpidevTransport",
    "Terc16SpiDevice",
    "SpiSnapshot",
    "TRIT_UNKNOWN",
    "TRIT_TRUE",
    "TRIT_FALSE",
    "TRIT_CONTRADICTION",
]
