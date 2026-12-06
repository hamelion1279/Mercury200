"""
Pin-level SPI protocol test for TERC-16 (Protocol v2.0).

Runs against the Yosys CXXRTL cycle-accurate RTL model of `terc16_spi_regs`
(`build_hw/libterc16_spi.so`) through `CxxrtlSpiTransport`. This exercises
the actual synthesised SPI slave RTL, register map and Belnap core at the
pins (SCK/CS/MOSI/MISO) — it is RTL simulation, not physical FPGA hardware.

The same test vectors are mirrored in Verilog in `tb_terc16_spi_top.v` for
conventional simulators (Icarus Verilog / Verilator) and, via
`SpidevTransport`, can be re-run against a real iCEBreaker board.

Usage:
    PYTHONPATH=. /tmp/exp_venv/bin/python3 ternary_fpga_lab/sim/test_spi_link.py \
        [--so build_hw/libterc16_spi.so] [--vcd ternary_fpga_lab/results/spi_trace.vcd]
"""
from __future__ import annotations

import argparse
import sys

from ternary_fpga_lab.sim.fpga_driver import TRIT_CONTRADICTION, TRIT_TRUE, TRIT_UNKNOWN, pack_rule_word
from ternary_fpga_lab.sim.spi_host import (
    CTRL_RUN,
    ERR_BAD_CMD,
    ERR_BAD_FACT,
    ERR_BAD_RULE,
    ERR_BUSY_WRITE,
    ERR_FRAMING,
    REG_ASSERT,
    REG_CONTROL,
    REG_RULE_CTRL,
    REG_RULE_IDX,
    REG_RULE_W0,
    REG_SCRATCH,
    CxxrtlSpiTransport,
    Terc16SpiDevice,
)


def check(cond: bool, label: str) -> None:
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    if not cond:
        raise AssertionError(label)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--so", default="build_hw/libterc16_spi.so")
    ap.add_argument("--vcd", default=None)
    args = ap.parse_args()

    transport = CxxrtlSpiTransport(args.so, vcd_trace_path=args.vcd)
    dev = Terc16SpiDevice(transport)
    try:
        print("== 1. Identity, STATUS and SCRATCH loopback ==")
        check(dev.check_id(), "ID bytes 'T','C' and VERSION=0x20")
        for pattern in (0x00, 0xFF, 0xA5, 0x3C):
            dev.write_reg(REG_SCRATCH, pattern)
            check(dev.read_reg(REG_SCRATCH) == pattern, f"SCRATCH loopback 0x{pattern:02X}")
        check(dev.error_flags() == 0, "no error flags after clean transactions")

        print("== 2. Error paths: framing / bad fact / bad command / bad rule ==")
        transport.send_partial(0x80 | REG_SCRATCH, 3)
        check(bool(dev.error_flags() & ERR_FRAMING), "mid-byte CS rise sets ERR_FRAMING")
        dev.clear_errors()
        check(dev.error_flags() == 0, "ERR_FLAGS write-1-to-clear works")

        dev.assert_trit(5, TRIT_CONTRADICTION)  # trit 0b11 is not a legal evidence input
        check(bool(dev.error_flags() & ERR_BAD_FACT), "ASSERT trit=0b11 sets ERR_BAD_FACT")
        dev.clear_errors()

        dev.write_reg(REG_CONTROL, 0x7F)
        check(bool(dev.error_flags() & ERR_BAD_CMD), "CONTROL=0x7F sets ERR_BAD_CMD")
        dev.clear_errors()

        bad_word = pack_rule_word(0, False, 1, True) & ~0x3  # valid=1 but dst effect=0b00
        dev.write_reg(REG_RULE_IDX, 5)
        dev.write_regs(REG_RULE_W0, [bad_word & 0xFF, (bad_word >> 8) & 0xFF, (bad_word >> 16) & 0x3, 0x01])
        check(bool(dev.error_flags() & ERR_BAD_RULE), "rule with effect=0b00 sets ERR_BAD_RULE")
        dev.clear_errors()

        dev.write_reg(REG_RULE_IDX, 40)  # beyond 32-slot BRAM table
        good_word = pack_rule_word(0, False, 1, True)
        dev.write_regs(REG_RULE_W0, [good_word & 0xFF, (good_word >> 8) & 0xFF, (good_word >> 16) & 0x3, 0x01])
        check(bool(dev.error_flags() & ERR_BAD_RULE), "rule_idx=40 sets ERR_BAD_RULE")
        dev.clear_errors()

        print("== 3. Deduction with a missing premise (Unknown stays Unknown) ==")
        dev.clear_all()
        dev.load_rule(0, src1=0, src1_is_true=True, dst=2, dst_is_true=True, src2=1, src2_is_true=True)
        dev.load_rule(1, src1=2, src1_is_true=True, dst=3, dst_is_true=True)
        dev.load_rule(2, src1=4, src1_is_true=True, dst=5, dst_is_true=True)
        dev.assert_fact(0, True)
        dev.assert_fact(4, True)
        dev.run()
        snap = dev.snapshot()
        check(snap.states[2] == TRIT_UNKNOWN and snap.states[3] == TRIT_UNKNOWN,
              "nodes 2,3 remain 0 (UNKNOWN) while premise 1 is missing")
        check(dev.query(3) == TRIT_UNKNOWN, "QUERY_STATE(node3) == UNKNOWN")
        check(snap.states[5] == TRIT_TRUE, "independent node5 == +1")
        check(not snap.any_contradiction, "no contradiction in clean scenario")

        dev.assert_fact(1, True)
        dev.run()
        snap = dev.snapshot()
        check(snap.states[2] == TRIT_TRUE and snap.states[3] == TRIT_TRUE,
              "after asserting premise 1: nodes 2,3 == +1")
        check(snap.hw_clk_cycles > 0 and snap.sweep_passes >= 2,
              f"hardware counters advance (cycles={snap.hw_clk_cycles}, sweeps={snap.sweep_passes})")

        print("== 4. Contradiction (Belnap bottom) with paraconsistent isolation ==")
        dev.load_rule(3, src1=6, src1_is_true=True, dst=2, dst_is_true=False)
        dev.assert_fact(6, True)
        dev.run()
        snap = dev.snapshot()
        check(snap.states[2] == TRIT_CONTRADICTION, "node2 == CONTRADICTION (0b11)")
        check(2 in snap.contradiction_nodes, "contradiction_mask contains node2")
        check(snap.any_contradiction, "STATUS.ANY_CONTRADICTION via snapshot")
        check(snap.states[5] == TRIT_TRUE and 5 not in snap.contradiction_nodes,
              "unrelated node5 stays +1 (no principle of explosion)")

        print("== 5. CLEAR_FACTS keeps the rule table ==")
        dev.clear_facts()
        snap = dev.snapshot()
        check(all(v == TRIT_UNKNOWN for v in snap.states.values()), "all states cleared to UNKNOWN")
        dev.assert_fact(0, True)
        dev.assert_fact(1, True)
        dev.assert_fact(4, True)
        dev.run()
        snap = dev.snapshot()
        check(snap.states[3] == TRIT_TRUE and snap.states[5] == TRIT_TRUE,
              "rules still loaded: nodes 3,5 == +1 after re-asserting facts")

        print("== 6. Busy-write rejection (long reverse-ordered chain) ==")
        dev.clear_all()
        # BRAM slot order is reverse to data flow -> one new node per sweep,
        # so inference takes ~16 sweeps while the next SPI write arrives.
        for slot, src in enumerate(range(14, -1, -1)):
            dev.load_rule(slot, src1=src, src1_is_true=True, dst=src + 1, dst_is_true=True)
        dev.assert_fact(0, True)
        dev.write_reg(REG_CONTROL, CTRL_RUN)          # start, do NOT wait
        dev.write_reg(REG_ASSERT, (TRIT_TRUE << 4) | 7)  # arrives while BUSY
        check(bool(dev.error_flags() & ERR_BUSY_WRITE), "write during inference sets ERR_BUSY_WRITE")
        dev.clear_errors()
        snap = dev.snapshot()  # waits for fixpoint
        check(snap.states[15] == TRIT_TRUE, "chain reaches node15 == +1")
        check(snap.sweep_passes >= 8, f"multi-sweep inference (sweeps={snap.sweep_passes})")

        print("\nALL SPI LINK TESTS PASSED")
        return 0
    finally:
        transport.close()


if __name__ == "__main__":
    sys.exit(main())
