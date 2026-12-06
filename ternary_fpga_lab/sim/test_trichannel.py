"""
Unit tests for TriChannel consistency (Word / Thought / Image).

Includes the smoke example: text says the pump is on, the logical model
says it cannot be (no power evidence chain), the world image shows the
shaft rotating -> the Thought channel's premise is the suspect.

Usage:
    PYTHONPATH=. /tmp/exp_venv/bin/python3 ternary_fpga_lab/sim/test_trichannel.py
"""
from __future__ import annotations

import sys

from ternary_fpga_lab.terc_router.trichannel import (
    IMAGE,
    THOUGHT,
    WORD,
    ChannelView,
    ConsistencyChecker,
    rebuild_tracker_without,
)
from ternary_fpga_lab.terc_router.evidence import PLANT_RULES

T, F, U, B = 0b01, 0b10, 0b00, 0b11


def check(cond: bool, label: str) -> None:
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    if not cond:
        raise AssertionError(label)


def main() -> int:
    chk = ConsistencyChecker()

    print("== Smoke example: pump on (word), no power (thought), shaft spins (image) ==")
    views = [
        ChannelView(WORD, {0: T}),
        ChannelView(THOUGHT, {0: F}),
        ChannelView(IMAGE, {0: T}),
    ]
    d = chk.compare(views)
    check(len(d) == 1 and d[0].node == 0 and d[0].suspect_channel == THOUGHT
          and d[0].kind == "MAJORITY_CONFLICT",
          "2-vs-1: THOUGHT is suspect for node 0")

    print("== Agreement / abstention cases ==")
    views = [ChannelView(WORD, {3: T}), ChannelView(THOUGHT, {3: T, 4: T}), ChannelView(IMAGE, {3: T})]
    check(chk.compare(views) == [], "all channels agree -> no discrepancy")
    views = [ChannelView(WORD, {3: U}), ChannelView(THOUGHT, {3: T}), ChannelView(IMAGE, {})]
    check(chk.compare(views) == [], "unknown / missing channels abstain -> no discrepancy")

    print("== 1-vs-1 conflict: node localised, channel undetermined ==")
    views = [ChannelView(WORD, {3: T}), ChannelView(THOUGHT, {3: F}), ChannelView(IMAGE, {3: U})]
    d = chk.compare(views)
    check(len(d) == 1 and d[0].suspect_channel is None and d[0].kind == "PAIR_CONFLICT",
          "PAIR_CONFLICT with suspect=None")

    print("== Self-conflicted channel ==")
    views = [ChannelView(WORD, {}), ChannelView(THOUGHT, {3: B}), ChannelView(IMAGE, {})]
    d = chk.compare(views)
    check(len(d) == 1 and d[0].kind == "SINGLE_CONFLICTED" and d[0].suspect_channel == THOUGHT,
          "Belnap Both inside one channel -> SINGLE_CONFLICTED")

    print("== Quarantine by rebuild ==")
    facts = {0: T, 1: T, 2: T, 3: T}  # pump, pressure, sensor ok, temp high
    tr = rebuild_tracker_without(PLANT_RULES, facts, exclude_nodes=set())
    check(tr.run().states[5] == F, "with temp evidence: SafeToRun derived -1")
    tr2 = rebuild_tracker_without(PLANT_RULES, facts, exclude_nodes={3})
    snap2 = tr2.run()
    check(snap2.states[4] == U and snap2.states[5] == U,
          "temp node quarantined: Overheat/Safe become Unknown (ask, not wrong answer)")

    print("\nALL TRICHANNEL TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
