"""
Replay & certificate-lifecycle tests (stage 13): P1-P6.

  P1  replay a decision against its original graph version and
      reproduce the issued certificate (basis hash, voices);
  P2  replay against the new graph version shows the revoked grounds,
      while replay against the old version still reproduces history;
  P3  policy change with an unchanged graph: old certificates are NOT
      auto-restored — re-registration is required;
  P4  duplicate decision delivery is rejected (idempotency);
  P5  export the journal, "restart" from JSON, and recover identical
      statuses, explanations and replay results;
  P6  a revoked certificate can never be used again — even after the
      decision is re-certified, the new certificate is a different
      object and the old one stays revoked;
  +   explain() is deterministic across two independent runs.

Usage:
    PYTHONPATH=. /tmp/exp_venv/bin/python3 ternary_fpga_lab/sim/test_decision_replay.py
"""
from __future__ import annotations

import json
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
    CertificateRevokedError,
    DecisionLedger,
    DuplicateDecisionError,
)
from ternary_fpga_lab.terc_router.trichannel import IMAGE, THOUGHT, WORD

SIGNS = {0: {THOUGHT: 1, WORD: 1, IMAGE: 1},
         1: {THOUGHT: 1, WORD: 1, IMAGE: 1},
         3: {THOUGHT: -1, WORD: -1, IMAGE: -1}}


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
    store.submit(DependencyProposal(pid, ADD_EDGE, DOCUMENTATION, basis_ref="audit",
                                    subject_id=subject, component_id=comp, mechanism=POWER))
    store.approve(pid, approver="eng.ivanov")
    store.apply(pid)


def build_scenario():
    """Register D1 at v1, then add the shared rail (v2, v3)."""
    store = ProvenanceStore(build_graph())
    ledger = DecisionLedger(store)
    rec = ledger.register("D1", node=5, trit=0b10, premise_signs=SIGNS)
    cert_v1 = rec.current_cert_id
    apply_edge(store, "P-A", "PSU_A", "RAIL24")
    apply_edge(store, "P-B", "PSU_B", "RAIL24")
    return store, ledger, cert_v1


def main() -> int:
    print("== P1/P2: replay against old and new graph versions ==")
    store, ledger, cert_v1 = build_scenario()
    check(ledger.records["D1"].status == INVALIDATED, "rail change invalidated D1")
    r_old = ledger.replay("D1", at_version=1)
    check(r_old["certified"] and r_old["matches_issued_certificate"],
          "P1: replay at v1 reproduces the issued certificate (basis hash matches)")
    r_new = ledger.replay("D1", at_version=store.version)
    check(not r_new["certified"] and not r_new["matches_issued_certificate"],
          "P2: replay at current version shows the grounds are gone")
    check(ledger.replay("D1", at_version=1)["certified"],
          "P2: replay at v1 still reproduces history after the change")

    print("== P6: revoked certificates are unusable forever ==")
    try:
        ledger.require_active_certificate("D1")
        check(False, "revoked decision must not yield an active certificate")
    except CertificateRevokedError:
        check(True, "require_active_certificate raises after invalidation")
    store.rollback(to_version=1, approver="eng.ivanov")
    cert_now = ledger.require_active_certificate("D1")
    check(cert_now.cert_id != cert_v1 and cert_now.revalidated_from == cert_v1,
          "rollback -> NEW certificate chained from the revoked one")
    check(ledger.certificate_status(cert_v1) == "REVOKED",
          "old certificate stays REVOKED after re-certification")

    print("== P3: policy change blocks automatic restore ==")
    store2, ledger2, _ = build_scenario()
    ledger2.set_policy("cert-policy/2", min_voices=3)
    store2.rollback(to_version=1, approver="eng.ivanov")
    check(ledger2.records["D1"].status == INVALIDATED,
          "graph restored but policy changed: no automatic restore")
    try:
        ledger2.require_active_certificate("D1")
        check(False, "policy-stale certificate must not be usable")
    except CertificateRevokedError:
        check(True, "policy-stale certificate raises on use")
    rec2 = ledger2.register("D1b", node=5, trit=0b10, premise_signs=SIGNS)
    check(rec2.status == "UNCERTIFIED",
          "fresh registration under stricter policy evaluates honestly (3 voices unavailable)")

    print("== P4: duplicate delivery is rejected ==")
    try:
        ledger.register("D1", node=5, trit=0b10, premise_signs=SIGNS)
        check(False, "duplicate decision_id must raise")
    except DuplicateDecisionError:
        check(True, "duplicate decision_id -> DuplicateDecisionError")

    print("== P5: journal export -> restart -> identical recovery ==")
    store3, ledger3, _ = build_scenario()
    store3.rollback(to_version=1, approver="eng.ivanov")
    blob = json.dumps({"store": store3.export_state(), "ledger": ledger3.export_state()},
                      ensure_ascii=False, sort_keys=True)
    state = json.loads(blob)  # must survive a plain JSON round trip
    store3b = ProvenanceStore.restore_state(state["store"])
    ledger3b = DecisionLedger.restore(store3b, state["ledger"])
    check(ledger3b.records["D1"].status == ledger3.records["D1"].status == CERTIFIED,
          "statuses recovered identically")
    check(ledger3b.explain("D1") == ledger3.explain("D1"),
          "explanations recovered identically")
    check(ledger3b.replay("D1", at_version=1) == ledger3.replay("D1", at_version=1),
          "replay results recovered identically")
    check(ledger3b.require_active_certificate("D1").cert_id
          == ledger3.require_active_certificate("D1").cert_id,
          "active certificate identity recovered")

    print("== Determinism: two independent runs, identical explain() ==")
    _, ledger_a, _ = build_scenario()
    _, ledger_b, _ = build_scenario()
    check(json.dumps(ledger_a.explain("D1"), sort_keys=True)
          == json.dumps(ledger_b.explain("D1"), sort_keys=True),
          "identical history -> identical explanation, bit-for-bit")

    print("\nALL DECISION REPLAY TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
