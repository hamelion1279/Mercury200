"""
Decision Revalidation & Replay (stages 12-13): certificates as
immutable objects, model changes revoke them, replay reproduces them.

Two quantities are kept strictly separate:

  * the *determined value* of an assertion (basis of
    DECISION_ACCURACY, computed over ALL registered decisions), and
  * its *certification* (basis of CERTIFICATION_COVERAGE): whether the
    conclusion was backed by enough certifiably independent voices
    under the provenance graph version in force.

A certification is issued as an immutable `Certificate` object naming
the decision, the graph version, the *policy version* (certification
rules — a changed policy revokes trust just as a changed graph does),
and hashes of the provenance basis and the premises it rested on.
Certificates are never edited and never reused: when a model or
policy change breaks a decision's grounds, its certificate is revoked
(forever); if the decision later qualifies again, a NEW certificate
is issued, chained to the revoked one via `revalidated_from`. A
rollback restores the *possibility* of re-certification, never the
old certificate itself. `require_active_certificate` is the only way
consumers may rely on a certification, and it raises for anything
revoked, superseded, or policy-stale.

The ledger subscribes to the ProvenanceStore, so every approved model
change (or rollback) revalidates all registered decisions
automatically. `replay` recomputes a decision's evaluation against
any historical graph snapshot; `export_state` / restore make the
whole journal survive a restart bit-for-bit.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional, Tuple

from .audit import ProvenanceStore
from .provenance import ProvenanceGraph

CERTIFIED = "CERTIFIED"
UNCERTIFIED = "UNCERTIFIED"
INVALIDATED = "CERTIFICATION_INVALIDATED_BY_MODEL_CHANGE"

ACTIVE = "ACTIVE"
REVOKED = "REVOKED"


class CertificateRevokedError(RuntimeError):
    """Raised when code tries to rely on a non-active certificate."""


class DuplicateDecisionError(ValueError):
    """Raised on re-delivery of an already-registered decision id
    (idempotency guard, mirroring stage-5 event_id deduplication)."""


def _hash(obj) -> str:
    canon = json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class Certificate:
    """Immutable certification object. Never edited, never reused."""
    cert_id: str
    decision_id: str
    graph_version: int
    policy_version: str
    basis_hash: str
    premises_hash: str
    issued_at: int                              # logical clock (ledger sequence)
    revalidated_from: Optional[str] = None      # previous cert in the chain


@dataclass
class DecisionRecord:
    decision_id: str
    node: int
    trit: int                                   # the determined value
    premise_signs: Dict[int, Dict[str, Optional[int]]]  # node -> channel -> sign
    graph_version: int                          # version at registration
    status: str
    voices: Dict[int, int] = field(default_factory=dict)
    basis: frozenset = frozenset()
    log: List[dict] = field(default_factory=list)
    current_cert_id: Optional[str] = None
    cert_policy: Optional[str] = None           # policy the current/last cert was issued under


class DecisionLedger:
    """Registers decisions, issues/revokes certificates, revalidates
    on every provenance model or policy change, and replays history."""

    def __init__(self, store: ProvenanceStore, min_voices: int = 2,
                 policy_version: str = "cert-policy/1") -> None:
        self.store = store
        self.min_voices = min_voices
        self.policy_id = f"{policy_version}|min_voices={min_voices}"
        self.records: Dict[str, DecisionRecord] = {}
        self.certificates: Dict[str, Certificate] = {}
        self._revoked: Dict[str, dict] = {}     # cert_id -> revocation record
        self._seq = 0
        store.add_listener(self._on_model_change)

    # -- certification machinery ----------------------------------------

    def _basis(self, graph: ProvenanceGraph, channels: List[str]) -> frozenset:
        items = set()
        for ch in channels:
            for dep in graph.channel_deps.get(ch, set()):
                items.add(("CHDEP", ch, dep))
            for root in graph.roots(ch):
                items.add(("ROOT", ch, root))
                src = graph.sources.get(root)
                if src is not None:
                    items.add(("SURVEY", root, src.survey))
                    for comp, mech in src.depends_on:
                        items.add(("EDGE", root, comp, mech))
            for comp in graph.physical_roots(ch):
                comp_obj = graph.components.get(comp)
                if comp_obj is not None:
                    for up, mech in comp_obj.depends_on:
                        items.add(("EDGE", comp, up, mech))
        return frozenset(items)

    def _evaluate(self, graph: ProvenanceGraph,
                  premise_signs: Dict[int, Dict[str, Optional[int]]]
                  ) -> Tuple[bool, Dict[int, int], frozenset]:
        voices: Dict[int, int] = {}
        channels: List[str] = []
        certified = True
        for node, signs in premise_signs.items():
            decided = [c for c, s in signs.items() if s is not None]
            channels.extend(decided)
            v = graph.effective_voices(decided)
            voices[node] = v
            if v < self.min_voices:
                certified = False
        return certified, voices, self._basis(graph, sorted(set(channels)))

    def _issue(self, rec: DecisionRecord, basis: frozenset,
               revalidated_from: Optional[str] = None) -> Certificate:
        self._seq += 1
        cert = Certificate(
            cert_id=f"CERT-{self._seq:04d}",
            decision_id=rec.decision_id,
            graph_version=self.store.version,
            policy_version=self.policy_id,
            basis_hash=_hash(sorted(str(x) for x in basis)),
            premises_hash=_hash({str(k): v for k, v in rec.premise_signs.items()}),
            issued_at=self._seq,
            revalidated_from=revalidated_from,
        )
        self.certificates[cert.cert_id] = cert
        rec.current_cert_id = cert.cert_id
        rec.cert_policy = self.policy_id
        return cert

    def _revoke(self, rec: DecisionRecord, reason: str) -> None:
        if rec.current_cert_id is not None:
            self._revoked[rec.current_cert_id] = {
                "cert_id": rec.current_cert_id,
                "decision_id": rec.decision_id,
                "revoked_at_version": self.store.version,
                "reason": reason,
            }
            rec.current_cert_id = None

    # -- registry -------------------------------------------------------

    def register(self, decision_id: str, node: int, trit: int,
                 premise_signs: Dict[int, Dict[str, Optional[int]]]) -> DecisionRecord:
        if decision_id in self.records:
            raise DuplicateDecisionError(f"decision {decision_id!r} already registered")
        certified, voices, basis = self._evaluate(self.store.graph, premise_signs)
        rec = DecisionRecord(
            decision_id=decision_id, node=node, trit=trit,
            premise_signs=premise_signs, graph_version=self.store.version,
            status=CERTIFIED if certified else UNCERTIFIED,
            voices=voices, basis=basis)
        if certified:
            self._issue(rec, basis)
        rec.log.append({
            "version": self.store.version, "from": None, "to": rec.status,
            "cert_id": rec.current_cert_id,
            "reason": "registered; certified under this graph version"
                      if certified else "registered; insufficient certified voices",
        })
        self.records[decision_id] = rec
        return rec

    # -- revalidation -----------------------------------------------------

    def _on_model_change(self, event: dict) -> None:
        self.revalidate(reason=f"model change at v{event['version']} ({event['action']})")

    def set_policy(self, policy_version: str, min_voices: Optional[int] = None) -> List[dict]:
        """Change the certification policy. Existing certificates were
        issued under other rules and are NOT restored automatically:
        affected decisions stay invalidated until re-registered."""
        if min_voices is not None:
            self.min_voices = min_voices
        self.policy_id = f"{policy_version}|min_voices={self.min_voices}"
        return self.revalidate(reason=f"policy change to {self.policy_id}")

    def revalidate(self, reason: str = "") -> List[dict]:
        transitions: List[dict] = []
        for rec in self.records.values():
            certified_now, voices, basis = self._evaluate(self.store.graph, rec.premise_signs)
            old = rec.status
            policy_ok = rec.cert_policy in (None, self.policy_id)
            if old == CERTIFIED and not policy_ok:
                why = (f"certificate issued under {rec.cert_policy}; "
                       f"current policy is {self.policy_id}")
                self._revoke(rec, (reason + "; " if reason else "") + why)
                rec.status = INVALIDATED
                rec.log.append({"version": self.store.version, "from": old, "to": INVALIDATED,
                                "cert_id": None,
                                "reason": (reason + "; " if reason else "") + why})
                transitions.append({"decision_id": rec.decision_id, "from": old,
                                    "to": INVALIDATED, "version": self.store.version})
            elif old == CERTIFIED and (not certified_now or basis != rec.basis):
                bits = []
                if basis != rec.basis:
                    removed = sorted(str(x) for x in (rec.basis - basis))[:3]
                    added = sorted(str(x) for x in (basis - rec.basis))[:3]
                    bits.append(f"basis changed (removed {removed}, added {added})")
                if not certified_now:
                    bits.append(f"certified voices dropped: {rec.voices} -> {voices}")
                self._revoke(rec, (reason + "; " if reason else "") + "; ".join(bits))
                rec.status = INVALIDATED
                rec.log.append({"version": self.store.version, "from": old, "to": INVALIDATED,
                                "cert_id": None,
                                "reason": (reason + "; " if reason else "") + "; ".join(bits)})
                transitions.append({"decision_id": rec.decision_id, "from": old,
                                    "to": INVALIDATED, "version": self.store.version})
            elif old in (INVALIDATED, UNCERTIFIED) and certified_now:
                if not policy_ok:
                    rec.log.append({"version": self.store.version, "from": old, "to": old,
                                    "cert_id": None,
                                    "reason": (reason + "; " if reason else "")
                                              + f"certifiable again, but certificate was issued under "
                                                f"{rec.cert_policy}; current policy is {self.policy_id} — "
                                                f"re-registration required, no automatic restore"})
                    continue
                prev = rec.log[-1].get("cert_id") if rec.log else None
                old_cert = self._last_revoked_cert(rec.decision_id)
                basis_note = " (basis updated to current model)" if basis != rec.basis else ""
                rec.voices, rec.basis = voices, basis
                cert = self._issue(rec, basis, revalidated_from=old_cert)
                rec.status = CERTIFIED
                rec.log.append({"version": self.store.version, "from": old, "to": CERTIFIED,
                                "cert_id": cert.cert_id,
                                "reason": (reason + "; " if reason else "")
                                          + "certification (re)established under current model"
                                          + basis_note + f"; new certificate {cert.cert_id}"})
                transitions.append({"decision_id": rec.decision_id, "from": old,
                                    "to": CERTIFIED, "version": self.store.version})
            elif old == CERTIFIED:
                rec.voices = voices
        return transitions

    def _last_revoked_cert(self, decision_id: str) -> Optional[str]:
        ids = [cid for cid, r in self._revoked.items() if r["decision_id"] == decision_id]
        return ids[-1] if ids else None

    # -- certificate use ----------------------------------------------------

    def certificate_status(self, cert_id: str) -> str:
        if cert_id in self._revoked:
            return REVOKED
        cert = self.certificates.get(cert_id)
        if cert is None:
            raise KeyError(f"unknown certificate {cert_id!r}")
        rec = self.records[cert.decision_id]
        if rec.current_cert_id == cert_id and rec.status == CERTIFIED:
            return ACTIVE
        return REVOKED  # superseded or policy-stale: not usable

    def require_active_certificate(self, decision_id: str) -> Certificate:
        """The only sanctioned way to rely on a certification. Raises
        for uncertified, invalidated, revoked or policy-stale states."""
        rec = self.records[decision_id]
        if rec.status != CERTIFIED or rec.current_cert_id is None:
            raise CertificateRevokedError(
                f"decision {decision_id!r} has no active certificate (status {rec.status})")
        if rec.cert_policy != self.policy_id:
            raise CertificateRevokedError(
                f"certificate for {decision_id!r} was issued under {rec.cert_policy}, "
                f"current policy is {self.policy_id}")
        return self.certificates[rec.current_cert_id]

    # -- replay & explanation ---------------------------------------------

    def replay(self, decision_id: str, at_version: Optional[int] = None) -> dict:
        """Recompute a decision's certification against a historical
        graph snapshot (default: the version it was registered under).
        Deterministic: same journal -> same replay, bit-for-bit."""
        rec = self.records[decision_id]
        version = at_version if at_version is not None else rec.graph_version
        graph = self.store.graph_at(version)
        certified, voices, basis = self._evaluate(graph, rec.premise_signs)
        basis_hash = _hash(sorted(str(x) for x in basis))
        issued = [c for c in self.certificates.values()
                  if c.decision_id == decision_id and c.graph_version == version]
        return {
            "decision_id": decision_id,
            "at_version": version,
            "certified": certified,
            "voices": voices,
            "basis_hash": basis_hash,
            "matches_issued_certificate": bool(issued) and issued[-1].basis_hash == basis_hash,
        }

    def explain(self, decision_id: str) -> List[dict]:
        """Full status/certificate history of one decision."""
        return list(self.records[decision_id].log)

    # -- persistence --------------------------------------------------------

    def export_state(self) -> dict:
        return {
            "policy_id": self.policy_id,
            "min_voices": self.min_voices,
            "seq": self._seq,
            "records": {
                did: {
                    "node": r.node, "trit": r.trit,
                    "premise_signs": {str(k): v for k, v in r.premise_signs.items()},
                    "graph_version": r.graph_version, "status": r.status,
                    "voices": {str(k): v for k, v in r.voices.items()},
                    "basis": sorted(list(x) for x in r.basis),
                    "log": r.log, "current_cert_id": r.current_cert_id,
                    "cert_policy": r.cert_policy,
                } for did, r in self.records.items()
            },
            "certificates": [asdict(c) for c in self.certificates.values()],
            "revoked": self._revoked,
        }

    @classmethod
    def restore(cls, store: ProvenanceStore, state: dict) -> "DecisionLedger":
        policy_version, _, mv = state["policy_id"].rpartition("|min_voices=")
        ledger = cls(store, min_voices=int(mv), policy_version=policy_version)
        ledger._seq = state["seq"]
        for c in state["certificates"]:
            cert = Certificate(**c)
            ledger.certificates[cert.cert_id] = cert
        ledger._revoked = dict(state["revoked"])
        for did, r in state["records"].items():
            rec = DecisionRecord(
                decision_id=did, node=r["node"], trit=r["trit"],
                premise_signs={int(k): v for k, v in r["premise_signs"].items()},
                graph_version=r["graph_version"], status=r["status"],
                voices={int(k): v for k, v in r["voices"].items()},
                basis=frozenset(tuple(x) for x in r["basis"]),
                log=r["log"], current_cert_id=r["current_cert_id"],
                cert_policy=r["cert_policy"])
            ledger.records[did] = rec
        return ledger
