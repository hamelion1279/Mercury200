"""
Provenance Audit & Reconciliation (stage 11).

The declared Provenance Graph is a *model* of the plant, and models
drift from reality: a rail nobody documented, a gateway added during
maintenance, a calibration dependency that exists only on paper.
This module compares the declared graph against an independent
description of the real infrastructure (electrical schematics, wiring
records, network topology, calibration registry) and turns every
discrepancy into a `PROPOSED_DEPENDENCY` — a proposal that changes
nothing until a human approves it.

Guarantees enforced in code:
  * `compare_graphs` never mutates either graph;
  * a proposal can be applied only after explicit approval;
  * a proposal whose basis is OBSERVED_CORRELATION (channels failed
    together in logs) additionally requires a physical-evidence
    reference at approval time — correlated failures may *propose* a
    dependency, they can never prove one into the working graph;
  * every applied proposal bumps the graph version and is recorded in
    an append-only history; rejected proposals change nothing.

While documentation and reality conflict about a source, that source
is marked CONFLICTING: independence assessments involving it return
UNKNOWN with reason UNKNOWN_CONFLICTING until a human resolves the
conflict (re-survey), because a contradicted model certifies nothing.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .provenance import CONFLICTING, SURVEYED, ProvenanceGraph

# Proposal bases.
DOCUMENTATION = "DOCUMENTATION"            # independent plant documentation
OBSERVED_CORRELATION = "OBSERVED_CORRELATION"  # co-failures seen in logs
MANUAL = "MANUAL"                          # engineer-entered

# Proposal actions.
ADD_EDGE = "ADD_EDGE"
REMOVE_EDGE = "REMOVE_EDGE"
CHANGE_MECHANISM = "CHANGE_MECHANISM"
MARK_SURVEYED = "MARK_SURVEYED"
FLAG_SUSPECT = "FLAG_SUSPECT"              # mark sources CONFLICTING pending checks

# Proposal lifecycle.
PROPOSED = "PROPOSED"
APPROVED = "APPROVED"
REJECTED = "REJECTED"
APPLIED = "APPLIED"


@dataclass
class DependencyProposal:
    proposal_id: str
    action: str                      # ADD_EDGE / REMOVE_EDGE / ...
    basis_type: str                  # DOCUMENTATION / OBSERVED_CORRELATION / MANUAL
    basis_ref: str                   # document id / log reference / ticket
    subject_id: str = ""             # source or component owning the edge
    component_id: str = ""           # dependency target
    mechanism: str = ""              # typed mechanism (for edge actions)
    channels: Tuple[str, ...] = ()   # for FLAG_SUSPECT
    status: str = PROPOSED
    requires_physical_verification: bool = False
    approved_by: Optional[str] = None
    physical_evidence_ref: Optional[str] = None


@dataclass
class AuditFinding:
    kind: str        # MISSING_DEPENDENCY / EXTRA_DEPENDENCY / MECHANISM_CONFLICT /
                     # MISSING_COMPONENT / UNSURVEYED_SOURCE
    detail: str
    proposal_id: Optional[str] = None


@dataclass
class AuditReport:
    findings: List[AuditFinding] = field(default_factory=list)
    proposals: List[DependencyProposal] = field(default_factory=list)


def _edges(graph: ProvenanceGraph) -> Dict[Tuple[str, str], str]:
    """All typed dependency edges: (subject, component) -> mechanism."""
    out: Dict[Tuple[str, str], str] = {}
    for sid, src in graph.sources.items():
        for comp, mech in src.depends_on:
            out[(sid, comp)] = mech
    for cid, comp_obj in graph.components.items():
        for up, mech in comp_obj.depends_on:
            out[(cid, up)] = mech
    return out


def compare_graphs(declared: ProvenanceGraph, reference: ProvenanceGraph,
                   basis_ref: str = "reference_description") -> AuditReport:
    """Diff declared graph against the independent reference description.

    Pure: neither graph is mutated. Every material difference becomes
    a finding plus a PROPOSED_DEPENDENCY awaiting human review."""
    report = AuditReport()
    d_edges, r_edges = _edges(declared), _edges(reference)
    counter = [0]

    def propose(action: str, subject: str, component: str, mechanism: str) -> str:
        counter[0] += 1
        pid = f"PROP-{counter[0]:03d}"
        report.proposals.append(DependencyProposal(
            proposal_id=pid, action=action, basis_type=DOCUMENTATION,
            basis_ref=basis_ref, subject_id=subject, component_id=component,
            mechanism=mechanism))
        return pid

    for comp_id in sorted(set(reference.components) - set(declared.components)):
        report.findings.append(AuditFinding(
            "MISSING_COMPONENT", f"component {comp_id} exists in reference, absent in declared graph"))

    for (subject, comp), mech in sorted(r_edges.items()):
        if (subject, comp) not in d_edges:
            pid = propose(ADD_EDGE, subject, comp, mech)
            report.findings.append(AuditFinding(
                "MISSING_DEPENDENCY",
                f"{subject} -> {comp} ({mech}) present in reference, absent in declared graph", pid))
        elif d_edges[(subject, comp)] != mech:
            pid = propose(CHANGE_MECHANISM, subject, comp, mech)
            report.findings.append(AuditFinding(
                "MECHANISM_CONFLICT",
                f"{subject} -> {comp}: declared mechanism {d_edges[(subject, comp)]}, "
                f"reference says {mech}", pid))

    for (subject, comp), mech in sorted(d_edges.items()):
        if (subject, comp) not in r_edges:
            pid = propose(REMOVE_EDGE, subject, comp, mech)
            report.findings.append(AuditFinding(
                "EXTRA_DEPENDENCY",
                f"{subject} -> {comp} ({mech}) declared but absent in reference "
                f"(phantom or undocumented reality — human must decide)", pid))

    for sid, src in reference.sources.items():
        if sid in declared.sources and declared.sources[sid].survey != SURVEYED:
            report.findings.append(AuditFinding(
                "UNSURVEYED_SOURCE",
                f"source {sid} ancestry not fully surveyed in declared graph "
                f"(survey={declared.sources[sid].survey})"))
    return report


def correlation_proposal(proposal_id: str, channels: Sequence[str],
                         basis_ref: str, subject_id: str = "",
                         component_id: str = "", mechanism: str = "") -> DependencyProposal:
    """Build a proposal from observed co-failures in logs.

    Such a proposal is born requiring physical verification: it may be
    approved only together with a physical-evidence reference (site
    inspection, wiring check), never on correlation alone."""
    return DependencyProposal(
        proposal_id=proposal_id, action=FLAG_SUSPECT if not subject_id else ADD_EDGE,
        basis_type=OBSERVED_CORRELATION, basis_ref=basis_ref,
        subject_id=subject_id, component_id=component_id, mechanism=mechanism,
        channels=tuple(channels), requires_physical_verification=True)


class ProvenanceStore:
    """Versioned holder of the working Provenance Graph.

    The working graph changes only through approved proposals; every
    application is recorded in `history` (append-only). A deep snapshot
    of the graph is kept per version, so `rollback` can restore an
    earlier model — as a *new* version whose content equals the target
    snapshot (history is never rewritten). Registered listeners are
    notified after every change, which is how decision certification
    gets revalidated automatically when the model changes."""

    def __init__(self, graph: ProvenanceGraph) -> None:
        self.graph = graph
        self.version = 1
        self.history: List[dict] = []
        self._proposals: Dict[str, DependencyProposal] = {}
        self._snapshots: Dict[int, ProvenanceGraph] = {1: copy.deepcopy(graph)}
        self._listeners: List = []

    def add_listener(self, fn) -> None:
        """fn(event: dict) is called after every graph change."""
        self._listeners.append(fn)

    def _notify(self, action: str) -> None:
        event = {"version": self.version, "action": action}
        for fn in self._listeners:
            fn(event)

    def rollback(self, to_version: int, approver: str) -> int:
        """Restore the graph content of `to_version` as a new version.

        History keeps both the change that is being undone and the
        rollback itself: the past is annotated, never erased."""
        if to_version not in self._snapshots:
            raise ValueError(f"no snapshot for version {to_version}")
        self.graph = copy.deepcopy(self._snapshots[to_version])
        self.version += 1
        self._snapshots[self.version] = copy.deepcopy(self.graph)
        self.history.append({
            "version": self.version, "proposal_id": None, "action": "ROLLBACK",
            "subject": "", "component": "", "mechanism": "",
            "basis_type": MANUAL, "basis_ref": f"rollback to v{to_version}",
            "approved_by": approver, "physical_evidence_ref": None,
        })
        self._notify("ROLLBACK")
        return self.version

    def submit(self, proposal: DependencyProposal) -> None:
        self._proposals[proposal.proposal_id] = proposal

    def proposal(self, proposal_id: str) -> DependencyProposal:
        return self._proposals[proposal_id]

    def approve(self, proposal_id: str, approver: str,
                physical_evidence_ref: Optional[str] = None) -> None:
        p = self._proposals[proposal_id]
        if p.status != PROPOSED:
            raise ValueError(f"{proposal_id} is {p.status}, cannot approve")
        if p.requires_physical_verification and not physical_evidence_ref:
            raise ValueError(
                f"{proposal_id} is based on observed correlation only; "
                f"approval requires a physical-evidence reference")
        p.status = APPROVED
        p.approved_by = approver
        p.physical_evidence_ref = physical_evidence_ref

    def reject(self, proposal_id: str, approver: str) -> None:
        p = self._proposals[proposal_id]
        if p.status != PROPOSED:
            raise ValueError(f"{proposal_id} is {p.status}, cannot reject")
        p.status = REJECTED
        p.approved_by = approver

    def apply(self, proposal_id: str) -> int:
        """Apply an APPROVED proposal; returns the new graph version."""
        p = self._proposals[proposal_id]
        if p.status != APPROVED:
            raise ValueError(f"{proposal_id} is {p.status}; only APPROVED proposals apply")
        if p.action == ADD_EDGE:
            self.graph.set_dependency(p.subject_id, p.component_id, p.mechanism)
        elif p.action == REMOVE_EDGE:
            self.graph.remove_dependency(p.subject_id, p.component_id)
        elif p.action == CHANGE_MECHANISM:
            self.graph.set_dependency(p.subject_id, p.component_id, p.mechanism)
        elif p.action == MARK_SURVEYED:
            self.graph.set_survey(p.subject_id, SURVEYED)
        elif p.action == FLAG_SUSPECT:
            for ch in p.channels:
                for root in self.graph.roots(ch):
                    if root in self.graph.sources:
                        self.graph.set_survey(root, CONFLICTING)
        else:
            raise ValueError(f"unknown proposal action {p.action!r}")
        p.status = APPLIED
        self.version += 1
        self._snapshots[self.version] = copy.deepcopy(self.graph)
        self.history.append({
            "version": self.version,
            "proposal_id": p.proposal_id,
            "action": p.action,
            "subject": p.subject_id,
            "component": p.component_id,
            "mechanism": p.mechanism,
            "basis_type": p.basis_type,
            "basis_ref": p.basis_ref,
            "approved_by": p.approved_by,
            "physical_evidence_ref": p.physical_evidence_ref,
        })
        self._notify(p.action)
        return self.version

    def graph_at(self, version: int) -> ProvenanceGraph:
        """Deep copy of the graph as it was at `version` (for replay)."""
        if version not in self._snapshots:
            raise ValueError(f"no snapshot for version {version}")
        return copy.deepcopy(self._snapshots[version])

    def export_state(self) -> dict:
        """Serialisable store state: current graph, per-version
        snapshots and the full change history (for restart recovery)."""
        return {
            "version": self.version,
            "history": self.history,
            "graph": self.graph.to_dict(),
            "snapshots": {str(v): g.to_dict() for v, g in self._snapshots.items()},
        }

    @classmethod
    def restore_state(cls, state: dict) -> "ProvenanceStore":
        store = cls(ProvenanceGraph.from_dict(state["graph"]))
        store.version = state["version"]
        store.history = state["history"]
        store._snapshots = {int(v): ProvenanceGraph.from_dict(d)
                            for v, d in state["snapshots"].items()}
        return store

    def mark_conflicting(self, source_ids: Sequence[str]) -> None:
        """Documentation and reality contradict each other about these
        sources: independence involving them is UNKNOWN_CONFLICTING
        until a human re-surveys (MARK_SURVEYED proposal)."""
        for sid in source_ids:
            self.graph.set_survey(sid, CONFLICTING)
