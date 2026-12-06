"""
TERC Evidence Ingestion: PROPOSED_EVIDENCE -> validation -> commit.

Design rule (stage 4/5 architecture): a language model (or any other
untrusted producer) may only *propose* evidence. A proposal changes the
Belnap graph only after a deterministic validator checks:

  1. the proposition exists in the ontology;
  2. the node is committable at all (derived nodes must be *derived* by
     rules, never asserted as facts);
  3. the source channel is allowed for this kind of node (source is
     envelope metadata — text cannot upgrade its own authority);
  4. modality (uncertain / conditional language cannot commit facts);
  5. temporal freshness (per-node sequence numbers; stale replays die);
  6. conflict policy vs already-committed rails (trust-ordered:
     equal/higher trust conflicting evidence commits as Belnap Both and
     lets the controller isolate it; lower-trust conflicts are
     quarantined pending recheck).

Extractor confidence is recorded for audit but NEVER authorises a commit:
the graph's formal state must not become another probabilistic classifier.

The validator is stateful and every decision is written to an audit
ledger (proposal in, decision + reason code out). Nothing here generates
text; extractors implement the `EvidenceExtractor` interface and a real
LLM plugs in through the JSON contract in docs/EVIDENCE_INGESTION.md.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Protocol, Sequence, Tuple

from .belnap import BelnapTracker, Rule

# ---------------------------------------------------------------------------
# Ontology: 16 propositions of the reference plant
# ---------------------------------------------------------------------------

class Source(str, Enum):
    SENSOR = "SENSOR"
    MAINTENANCE = "MAINTENANCE"
    OPERATOR = "OPERATOR"
    EXTERNAL_DOC = "EXTERNAL_DOC"
    LLM_INFERENCE = "LLM_INFERENCE"


TRUST_RANK = {
    Source.SENSOR: 3,
    Source.MAINTENANCE: 3,
    Source.OPERATOR: 2,
    Source.EXTERNAL_DOC: 1,
    Source.LLM_INFERENCE: 0,
}


class NodeKind(str, Enum):
    SENSOR_READING = "SENSOR_READING"
    EQUIPMENT_STATE = "EQUIPMENT_STATE"
    VALIDITY = "VALIDITY"      # e.g. "the temperature sensor itself is OK"
    DERIVED = "DERIVED"        # conclusion of rules; never committable


@dataclass(frozen=True)
class NodeSpec:
    idx: int
    name: str
    kind: NodeKind
    allowed_sources: Tuple[Source, ...]
    aliases: Tuple[str, ...] = ()


_S = Source
ONTOLOGY: Dict[int, NodeSpec] = {s.idx: s for s in [
    NodeSpec(0, "PumpRunning", NodeKind.EQUIPMENT_STATE, (_S.SENSOR, _S.OPERATOR), ("pump", "main pump")),
    NodeSpec(1, "PressureOk", NodeKind.SENSOR_READING, (_S.SENSOR, _S.OPERATOR), ("pressure",)),
    NodeSpec(2, "TempSensorOk", NodeKind.VALIDITY, (_S.MAINTENANCE, _S.OPERATOR), ("temperature sensor", "temp sensor")),
    NodeSpec(3, "TempHighReading", NodeKind.SENSOR_READING, (_S.SENSOR, _S.OPERATOR), ("temperature reading", "temperature", "overheat reading")),
    NodeSpec(4, "Overheat", NodeKind.DERIVED, (), ("overheat", "overheating")),
    NodeSpec(5, "SafeToRun", NodeKind.DERIVED, (), ("safe to run", "safety", "safe")),
    NodeSpec(6, "VibrationOk", NodeKind.SENSOR_READING, (_S.SENSOR, _S.OPERATOR), ("vibration",)),
    NodeSpec(7, "AuxCircuitOk", NodeKind.DERIVED, (), ("aux circuit", "auxiliary circuit")),
    NodeSpec(8, "ReadyToRun", NodeKind.DERIVED, (), ("ready to run", "readiness")),
    NodeSpec(9, "OilLevelOk", NodeKind.SENSOR_READING, (_S.SENSOR, _S.OPERATOR), ("oil level", "oil")),
    NodeSpec(10, "MotorCurrentHigh", NodeKind.SENSOR_READING, (_S.SENSOR,), ("motor current", "current")),
    NodeSpec(11, "ValveOpen", NodeKind.EQUIPMENT_STATE, (_S.SENSOR, _S.OPERATOR), ("valve",)),
    NodeSpec(12, "FlowOk", NodeKind.DERIVED, (), ("flow", "coolant flow")),
    NodeSpec(13, "CoolantPumpOn", NodeKind.EQUIPMENT_STATE, (_S.SENSOR, _S.OPERATOR), ("coolant pump",)),
    NodeSpec(14, "BearingWear", NodeKind.DERIVED, (), ("bearing wear", "bearing")),
    NodeSpec(15, "StandbyMode", NodeKind.EQUIPMENT_STATE, (_S.OPERATOR, _S.SENSOR), ("standby", "standby mode")),
]}
NAME2IDX = {s.name: s.idx for s in ONTOLOGY.values()}
DERIVED_NODES = {i for i, s in ONTOLOGY.items() if s.kind == NodeKind.DERIVED}

PLANT_RULES: List[Rule] = [
    Rule(2, True, 4, True, src2=3, src2_is_true=True),    # sensor ok & temp high -> overheat
    Rule(2, True, 4, False, src2=3, src2_is_true=False),  # sensor ok & temp not high -> no overheat
    Rule(0, True, 8, True, src2=1, src2_is_true=True),    # pump & pressure -> ready
    Rule(8, True, 5, True, src2=4, src2_is_true=False),   # ready & no overheat -> safe
    Rule(4, True, 5, False),                              # overheat -> not safe
    Rule(6, True, 7, True),                               # vibration ok -> aux ok
    Rule(9, True, 12, True, src2=13, src2_is_true=True),  # oil & coolant pump -> flow ok
    Rule(6, False, 14, True, src2=10, src2_is_true=True), # vibration bad & current high -> bearing wear
]


def make_plant_tracker() -> BelnapTracker:
    tr = BelnapTracker()
    for r in PLANT_RULES:
        tr.add_rule(r)
    return tr


# ---------------------------------------------------------------------------
# Proposals, decisions, ledger
# ---------------------------------------------------------------------------

class Modality(str, Enum):
    ASSERTED = "ASSERTED"
    UNCERTAIN = "UNCERTAIN"        # "possibly", "appears to", "suspected"
    CONDITIONAL = "CONDITIONAL"    # "if ... then ...", hypothetical


class Decision(str, Enum):
    COMMITTED = "COMMITTED"
    COMMITTED_CONFLICT = "COMMITTED_CONFLICT"
    QUARANTINED = "QUARANTINED"
    HELD_UNCERTAIN = "HELD_UNCERTAIN"
    HYPOTHESIS_ONLY = "HYPOTHESIS_ONLY"
    RULE_CANDIDATE = "RULE_CANDIDATE"
    REJECTED_UNKNOWN_PROPOSITION = "REJECTED_UNKNOWN_PROPOSITION"
    REJECTED_DERIVED_NODE = "REJECTED_DERIVED_NODE"
    REJECTED_SOURCE = "REJECTED_SOURCE"
    REJECTED_STALE = "REJECTED_STALE"
    REJECTED_DUPLICATE_EVENT = "REJECTED_DUPLICATE_EVENT"


@dataclass
class EvidenceProposal:
    proposition: str                 # ontology name as proposed (unresolved ok)
    polarity: bool                   # True = +evidence, False = -evidence
    source: Source                   # envelope channel metadata, NOT from text
    modality: Modality = Modality.ASSERTED
    seq: int = 0                     # per-stream sequence number
    span: str = ""                   # supporting text fragment (audit)
    confidence: Optional[float] = None  # recorded only; never authorises commit
    # Keyword-only in practice: unique event identity (idempotent delivery).
    # Kept last so positional (proposition, polarity, source, modality, seq,
    # span) construction used by extractors stays unambiguous.
    event_id: Optional[str] = None


@dataclass
class LedgerEntry:
    proposal: EvidenceProposal
    decision: Decision
    reason: str
    node_idx: Optional[int]


class EvidenceValidator:
    """Deterministic gate between PROPOSED_EVIDENCE and the Belnap graph."""

    def __init__(self, tracker: BelnapTracker):
        self.tracker = tracker
        self.ledger: List[LedgerEntry] = []
        self._seen_event_ids: set = set()
        self._last_committed_seq: Dict[int, int] = {}
        self._rail_source: Dict[Tuple[int, bool], Source] = {}  # (node, polarity) -> committing source
        self.hypotheses: List[EvidenceProposal] = []   # LLM inferences live here, not in the graph
        self.rule_candidates: List[EvidenceProposal] = []

    # -- main entry ---------------------------------------------------------
    def submit(self, p: EvidenceProposal) -> LedgerEntry:
        entry = self._decide(p)
        self.ledger.append(entry)
        if entry.decision in (Decision.COMMITTED, Decision.COMMITTED_CONFLICT):
            assert entry.node_idx is not None
            self.tracker.assert_fact(entry.node_idx, p.polarity)
            self._last_committed_seq[entry.node_idx] = p.seq
            self._rail_source[(entry.node_idx, p.polarity)] = p.source
        elif entry.decision == Decision.HYPOTHESIS_ONLY:
            self.hypotheses.append(p)
        elif entry.decision == Decision.RULE_CANDIDATE:
            self.rule_candidates.append(p)
        return entry

    def _decide(self, p: EvidenceProposal) -> LedgerEntry:
        def out(d: Decision, reason: str, node: Optional[int] = None) -> LedgerEntry:
            return LedgerEntry(p, d, reason, node)

        # 0. Idempotent delivery: the same event arriving twice (retries,
        #    multi-path delivery) must change the graph at most once.
        if p.event_id is not None:
            if p.event_id in self._seen_event_ids:
                return out(Decision.REJECTED_DUPLICATE_EVENT,
                           f"event_id '{p.event_id}' already processed", None)
            self._seen_event_ids.add(p.event_id)

        # 1. Ontology.
        idx = NAME2IDX.get(p.proposition)
        if idx is None:
            return out(Decision.REJECTED_UNKNOWN_PROPOSITION,
                       f"proposition '{p.proposition}' not in ontology", None)
        spec = ONTOLOGY[idx]

        # 2. Derived nodes are conclusions, not evidence.
        if spec.kind == NodeKind.DERIVED:
            if p.source == Source.LLM_INFERENCE:
                return out(Decision.HYPOTHESIS_ONLY,
                           "derived-node claim from LLM kept as hypothesis, not evidence", idx)
            return out(Decision.REJECTED_DERIVED_NODE,
                       f"{spec.name} is DERIVED: it must follow from rules, not be asserted", idx)

        # 3. Source authority (LLM can never commit facts directly).
        if p.source == Source.LLM_INFERENCE:
            return out(Decision.HYPOTHESIS_ONLY,
                       "LLM_INFERENCE may propose hypotheses only; no direct commit", idx)
        if p.source not in spec.allowed_sources:
            return out(Decision.REJECTED_SOURCE,
                       f"source {p.source.value} not allowed for {spec.kind.value} node {spec.name}", idx)

        # 4. Modality.
        if p.modality == Modality.UNCERTAIN:
            return out(Decision.HELD_UNCERTAIN,
                       "uncertain modality ('possibly/appears'): held for confirmation", idx)
        if p.modality == Modality.CONDITIONAL:
            return out(Decision.RULE_CANDIDATE,
                       "conditional statement stored as rule candidate, not a fact", idx)

        # 5. Temporal freshness (per-node committed sequence).
        last = self._last_committed_seq.get(idx, -1)
        if p.seq <= last:
            return out(Decision.REJECTED_STALE,
                       f"seq {p.seq} <= last committed seq {last} for {spec.name}", idx)

        # 6. Conflict policy against committed rails.
        snap_states = self.tracker.facts  # node -> asserted trit so far
        current = snap_states.get(idx, 0)
        new_rail = 0b01 if p.polarity else 0b10
        opposite = 0b10 if p.polarity else 0b01
        if current & opposite and not (current & new_rail):
            opp_source = self._rail_source.get((idx, not p.polarity))
            opp_trust = TRUST_RANK[opp_source] if opp_source else 0
            if TRUST_RANK[p.source] >= opp_trust:
                return out(Decision.COMMITTED_CONFLICT,
                           f"conflicts with {opp_source.value if opp_source else '?'} evidence: "
                           "committing both rails (Belnap Both); controller will isolate", idx)
            return out(Decision.QUARANTINED,
                       f"conflicts with higher/equal-trust {opp_source.value if opp_source else '?'} "
                       "evidence: quarantined pending recheck", idx)

        return out(Decision.COMMITTED, "all checks passed", idx)


# ---------------------------------------------------------------------------
# Extractors
# ---------------------------------------------------------------------------

class EvidenceExtractor(Protocol):
    def extract(self, text: str, source: Source, seq: int) -> List[EvidenceProposal]:
        ...


# Phrase tables for the deterministic surrogate extractor. In a deployed
# system this role is played by an LLM constrained to the JSON contract;
# here it is a transparent stand-in so the pipeline is testable offline.
_POS_PHRASES: Dict[int, Tuple[str, ...]] = {
    0: ("pump is running", "pump running", "pump is on", "pump works", "pump operating"),
    1: ("pressure is normal", "pressure normal", "pressure is ok", "pressure within norm", "pressure is nominal"),
    2: ("temperature sensor is ok", "temperature sensor is healthy", "temp sensor is ok", "temperature sensor works", "temperature sensor is functional"),
    3: ("temperature is high", "temperature high", "temperature reading is high", "high temperature", "temperature is elevated", "temperature above threshold"),
    4: ("overheating", "overheat detected", "unit is overheating"),
    5: ("safe to run", "safe to operate", "operation is safe"),
    6: ("vibration is normal", "vibration normal", "no abnormal vibration", "vibration is ok", "vibration within limits"),
    7: ("aux circuit is ok", "auxiliary circuit is ok", "aux circuit ok"),
    8: ("ready to run", "unit is ready", "ready for operation"),
    9: ("oil level is normal", "oil level normal", "oil level is ok", "oil is sufficient"),
    10: ("motor current is high", "current is high", "high motor current", "current above nominal"),
    11: ("valve is open", "valve open", "valve has opened"),
    12: ("flow is normal", "flow is ok", "coolant flow is normal", "flow within norm"),
    13: ("coolant pump is on", "coolant pump is running", "coolant pump on"),
    14: ("bearing wear", "bearing is worn", "worn bearing"),
    15: ("standby mode is active", "unit is in standby", "standby mode on", "in standby mode"),
}
_NEG_PHRASES: Dict[int, Tuple[str, ...]] = {
    0: ("pump is not running", "pump stopped", "pump is off", "pump is down", "pump failed", "pump not running"),
    1: ("pressure is low", "pressure low", "pressure drop", "pressure is not normal", "low pressure", "pressure below norm"),
    2: ("temperature sensor is faulty", "temperature sensor failed", "temp sensor is faulty", "temperature sensor malfunction", "temperature sensor is broken", " faulty temperature sensor", "temperature sensor fault"),
    3: ("temperature is normal", "temperature is not high", "temperature within norm", "temperature is ok", "normal temperature", "temperature is low"),
    4: ("no overheating", "not overheating", "no overheat"),
    5: ("not safe to run", "unsafe to run", "operation is unsafe", "not safe to operate"),
    6: ("vibration is high", "high vibration", "abnormal vibration", "vibration is excessive", "increased vibration"),
    7: ("aux circuit fault", "auxiliary circuit fault", "aux circuit is faulty"),
    8: ("not ready to run", "unit is not ready", "not ready for operation"),
    9: ("oil level is low", "low oil level", "oil level low", "insufficient oil"),
    10: ("motor current is normal", "current is normal", "current is not high", "normal current"),
    11: ("valve is closed", "valve closed", "valve has not opened", "valve is shut"),
    12: ("no flow", "flow is low", "low flow", "flow is absent", "coolant flow is low"),
    13: ("coolant pump is off", "coolant pump stopped", "coolant pump is not running"),
    14: ("bearing is ok", "no bearing wear", "bearing is healthy"),
    15: ("standby mode is off", "not in standby", "standby mode is inactive"),
}
_HEDGE = ("possibly", "maybe", "appears", "apparently", "suspected", "might be", "could be", "probably", "likely")
_CONDITIONAL = (" if ", "would ", "when ", "in case ", "should the", "will be if")


class RuleBasedExtractor:
    """Deterministic text -> proposals extractor (LLM surrogate for tests)."""

    def extract(self, text: str, source: Source, seq: int) -> List[EvidenceProposal]:
        low = " " + text.lower() + " "
        modality = Modality.ASSERTED
        if any(c in low for c in _CONDITIONAL):
            modality = Modality.CONDITIONAL
        elif any(h in low for h in _HEDGE):
            modality = Modality.UNCERTAIN
        # Collect candidate matches with spans, then apply maximal munch:
        # the longest, most specific phrase wins and suppresses generic
        # matches contained in its span (e.g. "coolant pump is on" must not
        # also assert PumpRunning via the substring "pump is on").
        candidates = []  # (start, end, node, polarity, phrase)
        for idx in range(16):
            for pol, table in ((False, _NEG_PHRASES), (True, _POS_PHRASES)):
                for phr in table.get(idx, ()):  # type: ignore[arg-type]
                    start = low.find(phr)
                    if start >= 0:
                        candidates.append((start, start + len(phr), idx, pol, phr.strip()))
                        break  # one match per (node, polarity) is enough
        candidates.sort(key=lambda c: (-(c[1] - c[0]), c[0]))
        kept_spans: List[Tuple[int, int]] = []
        chosen: Dict[int, Tuple[bool, str]] = {}
        for start, end, idx, pol, phr in candidates:
            if any(start < ke and ks < end for ks, ke in kept_spans):
                continue  # contained in / overlapping a longer specific match
            if idx in chosen:
                continue
            chosen[idx] = (pol, phr)
            kept_spans.append((start, end))
        return [
            EvidenceProposal(ONTOLOGY[idx].name, pol, source, modality, seq, phr)
            for idx, (pol, phr) in sorted(chosen.items())
        ]


class IngestionPipeline:
    """Extractor -> validator -> tracker, with a full audit ledger."""

    def __init__(self, extractor: EvidenceExtractor):
        self.tracker = make_plant_tracker()
        self.validator = EvidenceValidator(self.tracker)
        self.extractor = extractor

    def ingest_text(self, text: str, source: Source, seq: int) -> List[LedgerEntry]:
        return [self.validator.submit(p) for p in self.extractor.extract(text, source, seq)]

    def ingest_proposals(self, proposals: Sequence[EvidenceProposal]) -> List[LedgerEntry]:
        return [self.validator.submit(p) for p in proposals]

    def snapshot(self):
        return self.tracker.run()
