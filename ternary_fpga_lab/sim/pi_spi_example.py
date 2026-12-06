"""
Raspberry Pi -> iCEBreaker example for TERC-16 SPI Protocol v2.0.

Run ON the Pi (or any Linux SPI host) after flashing
`ternary_fpga_lab/results/terc16_icebreaker.bin` to the board:

    pip install spidev
    python3 ternary_fpga_lab/sim/pi_spi_example.py --device /dev/spidev0.0 --speed 1000000

Wiring (iCEBreaker PMOD1A <-> Pi GPIO header) and safety notes:
`ternary_fpga_lab/docs/HARDWARE_BRINGUP.md`. Do NOT run this in CI — there is
no SPI device in the sandbox; use `sim/test_spi_link.py` (CXXRTL) instead.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ternary_fpga_lab.sim.spi_host import SpidevTransport, Terc16SpiDevice, TRIT_TRUE, TRIT_UNKNOWN


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--device", default="/dev/spidev0.0")
    ap.add_argument("--speed", type=int, default=1_000_000, help="SCK Hz; keep <= sysclk/12 (1 MHz @ 12 MHz)")
    args = ap.parse_args()

    transport = SpidevTransport(args.device, speed_hz=args.speed, mode=0)
    dev = Terc16SpiDevice(transport)
    try:
        if not dev.check_id():
            print("ERROR: no TERC-16 v2.0 device answered (check wiring, bitstream, CS line)")
            return 1
        print("TERC-16 found: ID='TC', VERSION=0x20, STATUS=0x%02X" % dev.status())

        dev.write_reg(0x0F, 0xA5)
        assert dev.read_reg(0x0F) == 0xA5, "SCRATCH loopback failed"
        print("SCRATCH loopback OK")

        dev.clear_all()
        dev.load_rule(0, src1=0, src1_is_true=True, dst=2, dst_is_true=True, src2=1, src2_is_true=True)
        dev.load_rule(1, src1=2, src1_is_true=True, dst=3, dst_is_true=True)
        dev.assert_fact(0, True)
        dev.run()
        snap = dev.snapshot()
        print(f"With premise 1 missing: node3 trit={snap.states[3]} (expect {TRIT_UNKNOWN}=UNKNOWN)")

        dev.assert_fact(1, True)
        dev.run()
        snap = dev.snapshot()
        print(
            f"After asserting premise 1: node3 trit={snap.states[3]} (expect {TRIT_TRUE}=+1), "
            f"hw cycles={snap.hw_clk_cycles}, sweeps={snap.sweep_passes}, contra={snap.contradiction_nodes}"
        )
        return 0
    finally:
        transport.close()


if __name__ == "__main__":
    raise SystemExit(main())
