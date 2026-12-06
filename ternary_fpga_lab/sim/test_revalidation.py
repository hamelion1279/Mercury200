"""
Unit tests for Decision Revalidation (stage 12): R1 / R2 / R3.

  R1  a single-edge change invalidates only decisions whose basis
      intersects the change; unrelated decisions stay certified;
  R2  a new shared physical root makes previously independent
      evidence dependent and revokes its certification;
  R3  rollback to an earlier graph version restores the earlier
      certifications, while the explanation history preserves the
      whole CERTIFIED -> INVALIDATED -> CERTIFIED path.

Usage:
    PYTHONPATH=. /tmp/exp_venv/bin/python3 ternary_fpga_lab/sim/test_revalidation.py
"""
from __future__ import annotations

import sys

from ternary_fpga_lab.terc_router.audit import (
    ADD_EDGE,
    DOCUMENTATION,
    DependencyProposal,
    ProvenanceStore,
)
from ternary_fpga_lab.terc_router.provenance import POWER, ProvenanceGraph
from ternary_fpga_lab.terc_router.revalidation import (
    CERTIFIED,
    INVALIDATED,
    UNCERTIFIED,
    DecisionLedger,
)
from ternary_fpga_lab.terc_router.trichannel import IMAGE, THOUGHT, WORD


def check(cond: bool, label: str) -> None:
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    if not cond:
        raise AssertionError(label)


def build_graph() -> ProvenanceGraph:
    g = ProvenanceGraph()
    g.add_component("PSU_A", "POWER_SUPPLY"); g.add_component("PSU_B", "POWER_SUPPLY")
    g.add_source("S_TEL", "TELEMETRY", depends_on=[("PSU_A", POWER)])
    g.add_source("S_PANEL", "PANEL_FEED", depends_on=[("PSU_A", POWER)])
    g.add_source("S_B", "SENSOR", depends_on=[("PSU_B", POWER)])
    g.add_channel(THOUGHT, ["S_TEL"]); g.add_channel(WORD, ["S_PANEL"]); g.add_channel(IMAGE, ["S_B"])
    return g


def apply_edge(store: ProvenanceStore, pid: str, subject: str, comp: str) -> None:
    if comp not in store.graph.components:
        store.graph.add_component(comp, "COMPONENT")
    store.submit(DependencyProposal(pid, ADD_EDGE, DOCUMENTATION, basis_ref="audit doc",
                                    subject_id=subject, component_id=comp, mechanism=POWER))
    store.approve(pid, approver="eng.ivanov")
    store.apply(pid)


def main() -> int:
    signs_main = {0: {THOUGHT: 1, WORD: 1, IMAGE: 1},
                  1: {THOUGHT: 1, WORD: 1, IMAGE: 1},
                  3: {THOUGHT: -1, WORD: -1, IMAGE: -1}}
    signs_no_word = {9: {THOUGHT: 1, IMAGE: 1}}

    print("== Registration: certification is separate from the value ==")
    store = ProvenanceStore(build_graph())
    ledger = DecisionLedger(store)
    d1 = ledger.register("D1", node=5, trit=0b10, premise_signs=signs_main)
    d2 = ledger.register("D2", node=9, trit=0b01, premise_signs=signs_no_word)
    d3 = ledger.register("D3", node=5, trit=0b10,
                         premise_signs={3: {THOUGHT: -1, WORD: -1}})  # one cluster only
    check(d1.status == CERTIFIED and d2.status == CERTIFIED,
          "two independent clusters -> CERTIFIED")
    check(d3.status == UNCERTIFIED and d3.trit == 0b10,
          "single cluster -> UNCERTIFIED, but the determined value is kept")

    print("== R1: one edge change invalidates only intersecting bases ==")
    apply_edge(store, "P-R1", "S_PANEL", "GATEWAY_X")
    check(ledger.records["D1"].status == INVALIDATED,
          "D1 rested on WORD/S_PANEL ancestry -> INVALIDATED")
    check(ledger.records["D2"].status == CERTIFIED,
          "D2 never involved WORD -> stays CERTIFIED")

    print("== R2: a new shared physical root revokes independence ==")
    apply_edge(store, "P-R2a", "PSU_A", "RAIL24")
    apply_edge(store, "P-R2b", "PSU_B", "RAIL24")
    a = store.graph.assess_independence(THOUGHT, IMAGE)
    check(a.status == "DEPENDENT", "both clusters now share RAIL24 -> DEPENDENT")
    check(ledger.records["D2"].status == INVALIDATED,
          "D2's two voices collapsed into one -> INVALIDATED")

    print("== R3: rollback restores certifications, history survives ==")
    store.rollback(to_version=1, approver="eng.ivanov")
    check(ledger.records["D1"].status == CERTIFIED and ledger.records["D2"].status == CERTIFIED,
          "rollback to v1 content restores both certifications")
    statuses = [e["to"] for e in ledger.explain("D1")]
    check(statuses == [CERTIFIED, INVALIDATED, CERTIFIED, INVALIDATED, CERTIFIED],
          "D1 path: certified -> invalidated (R1) -> re-certified under updated "
          f"basis -> invalidated (R2) -> restored by rollback: {statuses}")
    actions = [h["action"] for h in store.history]
    check("ROLLBACK" in actions and len(store.history) == 4,
          "history records all changes including the rollback (never rewritten)")

    print("\nALL REVALIDATION TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
