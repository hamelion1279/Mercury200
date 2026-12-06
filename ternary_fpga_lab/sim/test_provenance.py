"""
Unit tests for the Provenance Graph and provenance-aware checking.

Key property under test: agreement between channels that share an
information root is ONE voice, not corroboration — a correlated 2-vs-1
"majority" must be reclassified as a common-cause suspect, and
single-root unanimity must be flagged even when nothing disagrees.

Usage:
    PYTHONPATH=. /tmp/exp_venv/bin/python3 ternary_fpga_lab/sim/test_provenance.py
"""
from __future__ import annotations

import sys

from ternary_fpga_lab.terc_router.provenance import ProvenanceAwareChecker, ProvenanceGraph
from ternary_fpga_lab.terc_router.trichannel import IMAGE, THOUGHT, WORD, ChannelView

T, F, U, B = 0b01, 0b10, 0b00, 0b11


def check(cond: bool, label: str) -> None:
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    if not cond:
        raise AssertionError(label)


def graph_independent() -> ProvenanceGraph:
    g = ProvenanceGraph()
    g.add_source("S_TEL", "SENSOR_SUITE", "contact telemetry")
    g.add_source("S_OP", "OPERATOR", "operator gauges/claims")
    g.add_source("S_IMG", "WORLD_MODEL", "thermal/shaft model")
    g.add_channel(WORD, ["S_OP"])
    g.add_channel(THOUGHT, ["S_TEL"])
    g.add_channel(IMAGE, ["S_IMG"])
    return g


def main() -> int:
    print("== Roots and independence (independent design) ==")
    g = graph_independent()
    check(g.roots(WORD) == {"S_OP"} and g.roots(THOUGHT) == {"S_TEL"}, "direct roots resolved")
    check(g.independent(WORD, THOUGHT) and g.independent(THOUGHT, IMAGE), "channels pairwise independent")
    check(g.effective_voices([WORD, THOUGHT, IMAGE]) == 3, "3 effective voices")

    print("== Transitive derivation: WORD paraphrases THOUGHT ==")
    g2 = graph_independent()
    g2.add_channel(WORD, [THOUGHT])
    check(g2.roots(WORD) == {"S_TEL"}, "roots are transitive through channels")
    check(not g2.independent(WORD, THOUGHT), "paraphrasing channel is not independent")
    check(g2.effective_voices([WORD, THOUGHT, IMAGE]) == 2, "paraphrase collapses to 2 voices")

    print("== Correlated majority is not corroboration ==")
    views = [ChannelView(WORD, {3: T}), ChannelView(THOUGHT, {3: T}), ChannelView(IMAGE, {3: F})]
    conflicts, _ = ProvenanceAwareChecker(g2).analyse(views)
    check(len(conflicts) == 1 and conflicts[0].kind == "CORRELATED_CONFLICT"
          and conflicts[0].suspect_channel is None and conflicts[0].common_roots == {"S_TEL"},
          "shared-root majority -> CORRELATED_CONFLICT, suspect = common root S_TEL")

    print("== Independent majority still localises ==")
    conflicts, _ = ProvenanceAwareChecker(g).analyse(views)
    check(len(conflicts) == 1 and conflicts[0].kind == "LOCALISABLE"
          and conflicts[0].suspect_channel == IMAGE and conflicts[0].effective_voices == 3,
          "disjoint roots -> LOCALISABLE, odd channel suspect")

    print("== False unanimity: agreement from a single root ==")
    g3 = graph_independent()
    g3.add_channel(WORD, ["S_TEL"]); g3.add_channel(IMAGE, ["S_TEL"])
    views_ok = [ChannelView(WORD, {3: T}), ChannelView(THOUGHT, {3: T}), ChannelView(IMAGE, {3: T})]
    conflicts, risks = ProvenanceAwareChecker(g3).analyse(views_ok)
    check(conflicts == [] and len(risks) == 1 and risks[0].kind == "FALSE_UNANIMITY_RISK"
          and risks[0].effective_voices == 1 and risks[0].common_roots == {"S_TEL"},
          "unanimous but single-root -> FALSE_UNANIMITY_RISK (1 voice)")
    conflicts, risks = ProvenanceAwareChecker(g).analyse(views_ok)
    check(conflicts == [] and risks == [], "independent unanimity -> no risk flag")

    print("== Stage 9: derivation depth and kinds ==")
    g4 = graph_independent()
    g4.add_channel(WORD, [THOUGHT], kind="PARAPHRASE")
    prof = g4.profile(WORD)
    check(prof["depth"] == 2 and prof["kind"] == "PARAPHRASE",
          "paraphrase of a direct channel: depth 2, kind PARAPHRASE")
    check(g4.profile(THOUGHT)["depth"] == 1, "direct telemetry channel: depth 1")

    print("== Stage 9: shared physical fate (two sensors, one power supply) ==")
    g5 = ProvenanceGraph()
    g5.add_component("PSU_MAIN", "POWER_SUPPLY", "shared plant power")
    g5.add_component("PSU_BATT", "POWER_SUPPLY", "battery-backed supply")
    g5.add_source("S_T1", "SENSOR", "temperature sensor 1", depends_on=["PSU_MAIN"])
    g5.add_source("S_T2", "SENSOR", "temperature sensor 2", depends_on=["PSU_MAIN"])
    g5.add_source("S_T3", "SENSOR", "temperature sensor 3", depends_on=["PSU_BATT"])
    g5.add_channel(WORD, ["S_T1"]); g5.add_channel(THOUGHT, ["S_T2"]); g5.add_channel(IMAGE, ["S_T3"])
    check(g5.independent(WORD, THOUGHT, physical=False),
          "distinct sensors: informationally independent")
    check(not g5.independent(WORD, THOUGHT, physical=True),
          "same PSU: NOT independent once physical fate counts")
    check(g5.effective_voices([WORD, THOUGHT, IMAGE], physical=False) == 3,
          "info-only counting sees 3 voices (the stage-8 blind spot)")
    check(g5.effective_voices([WORD, THOUGHT, IMAGE], physical=True) == 2,
          "physical counting collapses the PSU pair: 2 voices")
    check(g5.common_physical_causes([WORD, THOUGHT]) == {"PSU_MAIN"},
          "common physical cause of the pair = PSU_MAIN")
    check(g5.common_physical_causes([WORD, THOUGHT, IMAGE]) == set(),
          "no single physical cause spans all three")

    print("== Stage 9: physical sharing alone breaks a majority ==")
    g6 = ProvenanceGraph()
    g6.add_component("PANEL", "DISPLAY_PANEL", "operator panel")
    g6.add_source("S_PANEL", "PANEL_FEED", "panel readings", depends_on=["PANEL"])
    g6.add_source("S_VISION", "PANEL_ANALYTICS", "vision over panel", depends_on=["PANEL"])
    g6.add_source("S_DIRECT", "SENSOR", "direct sensor")
    g6.add_channel(WORD, ["S_PANEL"]); g6.add_channel(IMAGE, ["S_VISION"]); g6.add_channel(THOUGHT, ["S_DIRECT"])
    views61 = [ChannelView(WORD, {3: T}), ChannelView(IMAGE, {3: T}), ChannelView(THOUGHT, {3: F})]
    conflicts, _ = ProvenanceAwareChecker(g6).analyse(views61)
    check(len(conflicts) == 1 and conflicts[0].kind == "CORRELATED_CONFLICT"
          and conflicts[0].common_roots == {"PANEL"},
          "panel-shared majority -> CORRELATED_CONFLICT with cause PANEL")

    print("== Stage 10: typed dependency mechanisms ==")
    from ternary_fpga_lab.terc_router.provenance import (
        CALIBRATION, DEPENDENT, INDEPENDENT, NETWORK, POWER, SIGNAL_PATH, UNKNOWN as IND_UNKNOWN,
    )
    g7 = ProvenanceGraph()
    g7.add_component("PSU_X", "POWER_SUPPLY")
    g7.add_component("GW", "GATEWAY")
    g7.add_source("S_A", "SENSOR", depends_on=[("PSU_X", POWER), ("GW", NETWORK)])
    g7.add_source("S_B", "SENSOR", depends_on=[("PSU_X", POWER)])
    g7.add_channel(THOUGHT, ["S_A"]); g7.add_channel(IMAGE, ["S_B"])
    a7 = g7.assess_independence(THOUGHT, IMAGE)
    check(a7.status == DEPENDENT and ("PSU_X", POWER) in a7.shared and ("GW", NETWORK) not in a7.shared,
          "shared PSU typed POWER; unshared gateway not reported")

    print("== Stage 10 / F2: different PSUs, one upstream 24V rail ==")
    g8 = ProvenanceGraph()
    g8.add_component("RAIL24", "POWER_RAIL")
    g8.add_component("PSU_A", "POWER_SUPPLY", depends_on=[("RAIL24", POWER)])
    g8.add_component("PSU_B", "POWER_SUPPLY", depends_on=[("RAIL24", POWER)])
    g8.add_source("S_A", "SENSOR", depends_on=[("PSU_A", POWER)])
    g8.add_source("S_B", "SENSOR", depends_on=[("PSU_B", POWER)])
    g8.add_channel(THOUGHT, ["S_A"]); g8.add_channel(IMAGE, ["S_B"])
    check(g8.physical_roots(THOUGHT) == {"PSU_A", "RAIL24"},
          "physical roots are transitive through components")
    check(g8.common_cause_hypotheses([THOUGHT, IMAGE]) == [("RAIL24", POWER)],
          "only the rail is common to both chains: hypothesis (RAIL24, POWER)")

    print("== Stage 10 / F7: unknown independence is not independence ==")
    g9 = ProvenanceGraph()
    g9.add_component("PSU_A", "POWER_SUPPLY")
    g9.add_source("S_A", "SENSOR", depends_on=[("PSU_A", POWER)])
    g9.add_source("S_B", "SENSOR", ancestry_known=False)  # ancestry not surveyed
    g9.add_source("S_C", "SENSOR")
    g9.add_channel(THOUGHT, ["S_A"]); g9.add_channel(IMAGE, ["S_B"]); g9.add_channel(WORD, ["S_C"])
    check(g9.assess_independence(THOUGHT, IMAGE).status == IND_UNKNOWN,
          "unsurveyed ancestry -> UNKNOWN, not INDEPENDENT")
    check(g9.assess_independence(THOUGHT, WORD).status == INDEPENDENT,
          "surveyed disjoint pair still certifies INDEPENDENT")
    check(g9.effective_voices([WORD, THOUGHT, IMAGE]) == 2,
          "unsurveyed channel adds no voice (2 certified, not 3)")
    check(g9.assess_independence(THOUGHT, "UNDECLARED_CH").status == IND_UNKNOWN,
          "undeclared channel -> UNKNOWN")

    print("== Stage 10: checker reports typed hypotheses, not proven faults ==")
    views10 = [ChannelView(WORD, {3: T}), ChannelView(THOUGHT, {3: T}), ChannelView(IMAGE, {3: F})]
    g10 = ProvenanceGraph()
    g10.add_component("PSU_X", "POWER_SUPPLY")
    g10.add_source("S_A", "SENSOR", depends_on=[("PSU_X", POWER)])
    g10.add_source("S_B", "SENSOR", depends_on=[("PSU_X", POWER)])
    g10.add_source("S_C", "SENSOR")
    g10.add_channel(WORD, ["S_A"]); g10.add_channel(THOUGHT, ["S_B"]); g10.add_channel(IMAGE, ["S_C"])
    conflicts, _ = ProvenanceAwareChecker(g10).analyse(views10)
    check(conflicts and conflicts[0].kind == "CORRELATED_CONFLICT"
          and ("PSU_X", POWER) in conflicts[0].cause_hypotheses,
          "correlated majority carries hypothesis (PSU_X, POWER)")

    print("\nALL PROVENANCE TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
