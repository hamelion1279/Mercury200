"""
Unit tests for Provenance Audit & Reconciliation (stage 11).

Properties under test:
  * UNKNOWN reasons are structured (UNSURVEYED / INCOMPLETE /
    CONFLICTING) while the assessment stays three-valued;
  * compare_graphs finds missing / extra / conflicting dependencies
    and never mutates either graph;
  * proposals change the working graph only after approval, and a
    correlation-based proposal additionally demands a physical
    evidence reference;
  * versions and history track every applied change; rejections and
    unapproved proposals change nothing.

Usage:
    PYTHONPATH=. /tmp/exp_venv/bin/python3 ternary_fpga_lab/sim/test_provenance_audit.py
"""
from __future__ import annotations

import sys

from ternary_fpga_lab.terc_router.audit import (
    ADD_EDGE,
    DOCUMENTATION,
    FLAG_SUSPECT,
    MARK_SURVEYED,
    OBSERVED_CORRELATION,
    DependencyProposal,
    ProvenanceStore,
    compare_graphs,
    correlation_proposal,
)
from ternary_fpga_lab.terc_router.provenance import (
    NETWORK,
    PARTIAL,
    POWER,
    SIGNAL_PATH,
    SURVEYED,
    UNKNOWN,
    UNKNOWN_CONFLICTING,
    UNKNOWN_INCOMPLETE,
    UNKNOWN_UNSURVEYED,
    ProvenanceGraph,
)
from ternary_fpga_lab.terc_router.trichannel import IMAGE, THOUGHT

T, F, U, B = 0b01, 0b10, 0b00, 0b11


def check(cond: bool, label: str) -> None:
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    if not cond:
        raise AssertionError(label)


def base_graph() -> ProvenanceGraph:
    g = ProvenanceGraph()
    g.add_component("PSU_A", "POWER_SUPPLY")
    g.add_source("S_A", "SENSOR", depends_on=[("PSU_A", POWER)])
    g.add_source("S_B", "SENSOR")
    g.add_channel(THOUGHT, ["S_A"])
    g.add_channel(IMAGE, ["S_B"])
    return g


def main() -> int:
    print("== Structured UNKNOWN reasons ==")
    g = base_graph()
    g.set_survey("S_B", "UNSURVEYED")
    a = g.assess_independence(THOUGHT, IMAGE)
    check(a.status == UNKNOWN and a.unknown_reason == UNKNOWN_UNSURVEYED,
          "never surveyed -> UNKNOWN_UNSURVEYED")
    g.set_survey("S_B", PARTIAL)
    a = g.assess_independence(THOUGHT, IMAGE)
    check(a.status == UNKNOWN and a.unknown_reason == UNKNOWN_INCOMPLETE,
          "partially documented -> UNKNOWN_INCOMPLETE")
    g.set_survey("S_B", "CONFLICTING")
    a = g.assess_independence(THOUGHT, IMAGE)
    check(a.status == UNKNOWN and a.unknown_reason == UNKNOWN_CONFLICTING,
          "documentation contradicts reality -> UNKNOWN_CONFLICTING")

    print("== Audit diff: findings and proposals, no mutation ==")
    declared = base_graph()
    reference = base_graph()
    reference.add_component("RAIL24", "POWER_RAIL")
    reference.set_dependency("PSU_A", "RAIL24", POWER)          # missing upstream edge
    reference.set_dependency("S_B", "PSU_A", POWER)             # missing dependency
    reference.set_dependency("S_A", "INPUT_MODULE", SIGNAL_PATH)  # absent in declared
    before = (declared.roots(THOUGHT), declared.physical_roots(IMAGE))
    report = compare_graphs(declared, reference)
    kinds = [f.kind for f in report.findings]
    check("MISSING_DEPENDENCY" in kinds and "MISSING_COMPONENT" in kinds,
          "missing rail/component and edges found")
    check(all(p.status == "PROPOSED" and p.basis_type == DOCUMENTATION for p in report.proposals),
          "all findings become PROPOSED_DEPENDENCY (documentation basis)")
    check((declared.roots(THOUGHT), declared.physical_roots(IMAGE)) == before,
          "compare_graphs mutates neither graph")
    declared.set_dependency("S_B", "CAL_PROC", "CALIBRATION")   # phantom in declared
    report2 = compare_graphs(declared, reference)
    check(any(f.kind == "EXTRA_DEPENDENCY" for f in report2.findings),
          "phantom declared edge -> EXTRA_DEPENDENCY finding")
    declared.set_dependency("S_A", "INPUT_MODULE", POWER)       # wrong mechanism vs reference
    report3 = compare_graphs(declared, reference)
    check(any(f.kind == "MECHANISM_CONFLICT" for f in report3.findings),
          "same edge, different mechanism -> MECHANISM_CONFLICT")

    print("== Approval workflow: nothing applies without a human ==")
    store = ProvenanceStore(base_graph())
    pid = report.proposals[0].proposal_id
    p = report.proposals[0]
    store.submit(p)
    try:
        store.apply(pid)
        check(False, "apply without approval must raise")
    except ValueError:
        check(True, "apply without approval raises")
    store.approve(pid, approver="eng.ivanov")
    v = store.apply(pid)
    check(v == 2 and store.version == 2 and len(store.history) == 1,
          "approved proposal applies: version 2, history recorded")

    store2 = ProvenanceStore(base_graph())
    corr = correlation_proposal("PROP-C1", [THOUGHT, IMAGE], basis_ref="failure-log 2024-Q3")
    store2.submit(corr)
    try:
        store2.approve("PROP-C1", approver="eng.ivanov")
        check(False, "correlation proposal without physical evidence must raise")
    except ValueError:
        check(True, "correlation-only approval blocked without physical evidence")
    store2.approve("PROP-C1", approver="eng.ivanov", physical_evidence_ref="inspection ELC-221")
    store2.apply("PROP-C1")
    a = store2.graph.assess_independence(THOUGHT, IMAGE)
    check(a.status == UNKNOWN and a.unknown_reason == UNKNOWN_CONFLICTING,
          "applied FLAG_SUSPECT marks pair UNKNOWN_CONFLICTING pending resolution")
    store2.submit(DependencyProposal("PROP-M1", MARK_SURVEYED, DOCUMENTATION,
                                     basis_ref="re-survey ticket 17", subject_id="S_B"))
    store2.approve("PROP-M1", approver="eng.ivanov")
    store2.apply("PROP-M1")
    check(store2.graph.sources["S_B"].survey == SURVEYED,
          "MARK_SURVEYED resolves the conflict flag after re-survey")

    store3 = ProvenanceStore(base_graph())
    store3.submit(DependencyProposal("PROP-R1", ADD_EDGE, DOCUMENTATION, basis_ref="doc",
                                     subject_id="S_B", component_id="PSU_A", mechanism=POWER))
    store3.reject("PROP-R1", approver="eng.ivanov")
    check(store3.version == 1 and store3.graph.physical_roots(IMAGE) == set(),
          "rejected proposal: graph and version unchanged")

    print("\nALL PROVENANCE AUDIT TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
