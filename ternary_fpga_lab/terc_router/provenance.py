"""
Provenance Graph: where did each channel's information actually come from?

TriChannel agreement is only corroboration if the channels are
*provenance-independent* on that proposition. Three views fed by one
faulty sensor agree unanimously — and wrongly ("false unanimity").
This module tracks, per channel, the set of original sources ("roots")
its values transitively derive from, and re-interprets consistency:

  * a 2-vs-1 majority whose two agreeing channels share a root is NOT
    independent corroboration: the conflict is CORRELATED and the
    suspect is the shared root (a common cause), not the odd channel;
  * unanimous agreement whose decided channels trace to a single root
    carries ONE effective voice: flagged FALSE_UNANIMITY_RISK — not an
    observed error, but a structural warning that agreement must not be
    counted as confirmation;
  * `effective_voices` counts provenance-disjoint channels: the maximum
    number of channels (greedy, deterministic order) whose root sets are
    pairwise disjoint. A safety decision that must be corroborated can
    require >= 2 effective voices on its load-bearing premises.

The graph is declarative system knowledge (which sensor feeds which
pipeline, which channel paraphrases which), supplied by the system
designer — it is not inferred from the data it audits.

Stage 9 extends the graph with *depth and physical ancestry*: each
channel has a derivation kind (direct observation / transformed /
paraphrase / inference) and a depth, and sources declare the physical
components they depend on (power supplies, panels, sensor hardware).
Two formally distinct sensors on one power supply are informationally
independent but share a fate; corroboration counting uses both kinds
of roots, and `common_physical_causes` names the infrastructure whose
single failure explains a multi-channel fault.

Stage 10 types every dependency edge by mechanism (POWER, SIGNAL_PATH,
REFERENCE, NETWORK, CALIBRATION, ENVIRONMENT, SOFTWARE), lets
components depend on upstream components (two PSUs on one 24 V rail),
and makes independence three-valued: INDEPENDENT / DEPENDENT / UNKNOWN.
A source may declare `ancestry_known=False` (physical ancestry not
surveyed); pairs involving it assess UNKNOWN, and `effective_voices`
counts only *certifiably* independent voices — unknown independence
is not independence. Common causes are reported as typed hypotheses:
a localised failure domain from the declared model, whose actual
fault still requires independent diagnostic confirmation.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .trichannel import (
    WORD,
    THOUGHT,
    IMAGE,
    ChannelView,
    ConsistencyChecker,
    Discrepancy,
)


# Derivation kinds: how a channel's values relate to what it derives from.
DIRECT = "DIRECT_OBSERVATION"      # channel reads the source itself
TRANSFORMED = "TRANSFORMED"         # computed / re-encoded observation
PARAPHRASE = "PARAPHRASE"           # restatement of another representation
INFERENCE = "INFERENCE"             # derived conclusions of another channel


# Dependency mechanisms: how a single failure propagates to a channel.
POWER = "POWER"                 # shared power supply / rail
SIGNAL_PATH = "SIGNAL_PATH"     # shared measurement / input hardware
REFERENCE = "REFERENCE"         # shared reference signal source
NETWORK = "NETWORK"             # shared gateways / data transport
CALIBRATION = "CALIBRATION"     # shared calibration procedure / coefficients
ENVIRONMENT = "ENVIRONMENT"     # shared environmental conditions
SOFTWARE = "SOFTWARE"           # shared algorithm / configuration
INFORMATION = "INFORMATION"     # shared information source itself
UNSPECIFIED = "UNSPECIFIED"

# Independence assessment outcomes. UNKNOWN is a first-class result:
# unknown independence is NOT independence.
INDEPENDENT = "INDEPENDENT"
DEPENDENT = "DEPENDENT"
UNKNOWN = "UNKNOWN"

# Survey states of a source's physical ancestry, and the structured
# reasons an independence assessment can be UNKNOWN. The assessment
# itself stays three-valued; the reason tells the engineer what to do:
# survey the wiring (UNSURVEYED), find the missing documentation
# (INCOMPLETE), or resolve a documentation/reality contradiction
# (CONFLICTING).
SURVEYED = "SURVEYED"
UNSURVEYED = "UNSURVEYED"
PARTIAL = "PARTIAL"
CONFLICTING = "CONFLICTING"
UNKNOWN_UNSURVEYED = "UNKNOWN_UNSURVEYED"
UNKNOWN_INCOMPLETE = "UNKNOWN_INCOMPLETE"
UNKNOWN_CONFLICTING = "UNKNOWN_CONFLICTING"


def _typed_edges(depends_on: Sequence) -> Tuple[Tuple[str, str], ...]:
    """Normalise dependency declarations to (component_id, mechanism)."""
    out = []
    for d in depends_on:
        if isinstance(d, (tuple, list)):
            out.append((str(d[0]), str(d[1])))
        else:
            out.append((str(d), UNSPECIFIED))
    return tuple(out)


@dataclass
class Source:
    source_id: str
    kind: str            # e.g. SENSOR_SUITE / OPERATOR / WORLD_MODEL / DERIVED
    description: str = ""
    depends_on: Tuple[Tuple[str, str], ...] = ()   # (component, mechanism)
    survey: str = SURVEYED        # SURVEYED / UNSURVEYED / PARTIAL / CONFLICTING


@dataclass
class Component:
    component_id: str
    kind: str            # e.g. POWER_SUPPLY / DISPLAY_PANEL / NETWORK / SENSOR_HW
    description: str = ""
    depends_on: Tuple[Tuple[str, str], ...] = ()   # upstream components, typed


class ProvenanceGraph:
    """Channels depend on sources or on other channels (transitively).

    Two kinds of ancestry are tracked separately:
      * information roots — where the *content* originates;
      * physical roots — infrastructure components (power supplies,
        panels, sensor hardware) whose failure can corrupt or silence
        several formally distinct sources at once (shared fate).
    Independence of corroboration requires disjointness of both."""

    def __init__(self) -> None:
        self.sources: Dict[str, Source] = {}
        self.components: Dict[str, Component] = {}
        self.channel_deps: Dict[str, Set[str]] = {}  # channel -> source ids or channel names
        self.channel_kind: Dict[str, str] = {}       # channel -> derivation kind

    def add_source(self, source_id: str, kind: str, description: str = "",
                   depends_on: Sequence = (), ancestry_known: bool = True,
                   survey: Optional[str] = None) -> None:
        status = survey if survey is not None else (SURVEYED if ancestry_known else UNSURVEYED)
        self.sources[source_id] = Source(source_id, kind, description,
                                         _typed_edges(depends_on), status)

    def set_dependency(self, subject_id: str, component_id: str, mechanism: str) -> None:
        """Add or replace a typed dependency edge of a source/component."""
        if subject_id in self.sources:
            obj = self.sources[subject_id]
        elif subject_id in self.components:
            obj = self.components[subject_id]
        else:
            raise KeyError(f"unknown dependency subject {subject_id!r}")
        edges = [(c, m) for c, m in obj.depends_on if c != component_id]
        edges.append((component_id, mechanism))
        obj.depends_on = tuple(edges)

    def remove_dependency(self, subject_id: str, component_id: str) -> None:
        if subject_id in self.sources:
            obj = self.sources[subject_id]
        elif subject_id in self.components:
            obj = self.components[subject_id]
        else:
            raise KeyError(f"unknown dependency subject {subject_id!r}")
        obj.depends_on = tuple((c, m) for c, m in obj.depends_on if c != component_id)

    def set_survey(self, source_id: str, status: str) -> None:
        self.sources[source_id].survey = status

    def add_component(self, component_id: str, kind: str, description: str = "",
                      depends_on: Sequence = ()) -> None:
        self.components[component_id] = Component(component_id, kind, description,
                                                  _typed_edges(depends_on))

    def add_channel(self, channel: str, depends_on: Sequence[str], kind: str = DIRECT) -> None:
        self.channel_deps[channel] = set(depends_on)
        self.channel_kind[channel] = kind

    def roots(self, channel: str, _seen: Optional[Set[str]] = None) -> Set[str]:
        """Original source ids this channel transitively derives from."""
        seen = _seen if _seen is not None else set()
        out: Set[str] = set()
        for dep in self.channel_deps.get(channel, set()):
            if dep in self.sources:
                out.add(dep)
            elif dep in self.channel_deps and dep not in seen:
                seen.add(dep)
                out |= self.roots(dep, seen)
            else:
                # Unknown dependency: treat it as its own root so the
                # audit fails conservative (never invent independence).
                out.add(dep)
        return out

    def _component_closure(self, comp_id: str, mechanism: str,
                           seen: Set[str]) -> Set[Tuple[str, str]]:
        out = {(comp_id, mechanism)}
        if comp_id in seen:
            return out
        seen = seen | {comp_id}
        comp = self.components.get(comp_id)
        if comp is not None:
            for up_id, up_mech in comp.depends_on:
                out |= self._component_closure(up_id, up_mech, seen)
        return out

    def typed_physical_dependencies(self, channel: str,
                                    _seen: Optional[Set[str]] = None) -> Set[Tuple[str, str]]:
        """(component, mechanism) pairs this channel transitively depends
        on — through its sources, through channels it derives from, and
        through upstream components (PSU fed by a 24 V rail, ...)."""
        seen = _seen if _seen is not None else set()
        out: Set[Tuple[str, str]] = set()
        for dep in self.channel_deps.get(channel, set()):
            if dep in self.sources:
                for comp_id, mech in self.sources[dep].depends_on:
                    out |= self._component_closure(comp_id, mech, set())
            elif dep in self.components:
                out |= self._component_closure(dep, UNSPECIFIED, set())
            elif dep in self.channel_deps and dep not in seen:
                seen.add(dep)
                out |= self.typed_physical_dependencies(dep, seen)
        return out

    def physical_roots(self, channel: str) -> Set[str]:
        """Physical infrastructure components this channel depends on."""
        return {cid for cid, _ in self.typed_physical_dependencies(channel)}

    def all_dependencies(self, channel: str) -> Set[str]:
        """Information roots ∪ physical roots: everything whose failure
        or corruption can reach this channel."""
        return self.roots(channel) | self.physical_roots(channel)

    def shared_roots(self, a: str, b: str) -> Set[str]:
        return self.roots(a) & self.roots(b)

    def shared_dependencies(self, a: str, b: str) -> Set[str]:
        return self.all_dependencies(a) & self.all_dependencies(b)

    def common_physical_causes(self, channels: Sequence[str]) -> Set[str]:
        """Physical components shared by ALL given channels: candidate
        common causes of a simultaneous multi-channel failure."""
        chans = list(channels)
        if not chans:
            return set()
        common = self.physical_roots(chans[0])
        for ch in chans[1:]:
            common &= self.physical_roots(ch)
        return common

    def independent(self, a: str, b: str, physical: bool = True) -> bool:
        if self.shared_roots(a, b):
            return False
        if physical and (self.physical_roots(a) & self.physical_roots(b)):
            return False
        return True

    def depth(self, channel: str, _seen: Optional[Set[str]] = None) -> int:
        """Derivation depth: 1 = reads a source directly; each channel-
        to-channel hop (paraphrase, inference, transform) adds one."""
        seen = _seen if _seen is not None else set()
        sub = 0
        for dep in self.channel_deps.get(channel, set()):
            if dep in self.channel_deps and dep not in seen:
                seen.add(dep)
                sub = max(sub, self.depth(dep, seen))
        return 1 + sub

    def profile(self, channel: str) -> dict:
        """Full provenance profile of one channel."""
        return {
            "channel": channel,
            "kind": self.channel_kind.get(channel, DIRECT),
            "depth": self.depth(channel),
            "info_roots": sorted(self.roots(channel)),
            "physical_roots": sorted(self.physical_roots(channel)),
        }

    def ancestry_known(self, channel: str) -> bool:
        """True iff the channel is declared and every information source
        it traces to has fully surveyed physical ancestry."""
        if channel not in self.channel_deps:
            return False
        return all(self.sources[r].survey == SURVEYED
                   for r in self.roots(channel) if r in self.sources)

    def _unknown_reason(self, a: str, b: str) -> str:
        surveys: List[str] = []
        for ch in (a, b):
            if ch not in self.channel_deps or not self.roots(ch):
                return UNKNOWN_UNSURVEYED  # never even declared/surveyed
            surveys += [self.sources[r].survey for r in self.roots(ch) if r in self.sources]
        if CONFLICTING in surveys:
            return UNKNOWN_CONFLICTING
        if UNSURVEYED in surveys:
            return UNKNOWN_UNSURVEYED  # at least one ancestry never surveyed
        if PARTIAL in surveys:
            return UNKNOWN_INCOMPLETE  # surveyed, but documentation gaps remain
        return UNKNOWN_UNSURVEYED

    def assess_independence(self, a: str, b: str, physical: bool = True) -> "IndependenceAssessment":
        """Three-valued independence: INDEPENDENT / DEPENDENT / UNKNOWN.

        UNKNOWN whenever independence cannot be certified — a channel is
        undeclared, or either side's ancestry is incompletely surveyed.
        Unknown independence is never promoted to independence."""
        if a == b:
            return IndependenceAssessment(DEPENDENT, [(a, INFORMATION)], "same channel")
        shared_info = self.shared_roots(a, b)
        if shared_info:
            return IndependenceAssessment(
                DEPENDENT, sorted((r, INFORMATION) for r in shared_info),
                "shared information source")
        if physical:
            shared_phys = (self.typed_physical_dependencies(a)
                           & self.typed_physical_dependencies(b))
            if shared_phys:
                return IndependenceAssessment(
                    DEPENDENT, sorted(shared_phys), "shared physical dependency")
        if not self.roots(a) or not self.roots(b):
            return IndependenceAssessment(UNKNOWN, [], "undeclared channel provenance",
                                          unknown_reason=self._unknown_reason(a, b))
        if not self.ancestry_known(a) or not self.ancestry_known(b):
            return IndependenceAssessment(
                UNKNOWN, [], "ancestry incompletely surveyed: independence unverifiable",
                unknown_reason=self._unknown_reason(a, b))
        return IndependenceAssessment(INDEPENDENT, [], "disjoint surveyed ancestry")

    def common_cause_hypotheses(self, channels: Sequence[str]) -> List[Tuple[str, str]]:
        """Shared typed dependencies of ALL given channels, as
        *hypotheses* of a common cause — localised failure domains
        derived from the declared dependency model, not proven faults.
        Confirming one requires independent diagnostic evidence."""
        chans = list(channels)
        if not chans:
            return []
        common = self.typed_physical_dependencies(chans[0])
        for ch in chans[1:]:
            common &= self.typed_physical_dependencies(ch)
        return sorted(common)

    def to_dict(self) -> dict:
        """Serialise the full graph (for journals / restart recovery)."""
        return {
            "sources": {
                sid: {"kind": s.kind, "description": s.description,
                      "depends_on": [list(e) for e in s.depends_on], "survey": s.survey}
                for sid, s in self.sources.items()
            },
            "components": {
                cid: {"kind": c.kind, "description": c.description,
                      "depends_on": [list(e) for e in c.depends_on]}
                for cid, c in self.components.items()
            },
            "channel_deps": {ch: sorted(deps) for ch, deps in self.channel_deps.items()},
            "channel_kind": dict(self.channel_kind),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ProvenanceGraph":
        g = cls()
        for cid, c in data.get("components", {}).items():
            g.add_component(cid, c["kind"], c.get("description", ""),
                            depends_on=[tuple(e) for e in c.get("depends_on", [])])
        for sid, s in data.get("sources", {}).items():
            g.add_source(sid, s["kind"], s.get("description", ""),
                         depends_on=[tuple(e) for e in s.get("depends_on", [])],
                         survey=s.get("survey", SURVEYED))
        for ch, deps in data.get("channel_deps", {}).items():
            g.add_channel(ch, deps, kind=data.get("channel_kind", {}).get(ch, DIRECT))
        return g

    def effective_voices(self, channels: Sequence[str], physical: bool = True) -> int:
        """Number of *certifiably* independent voices (greedy).

        Deterministic: channels are considered in sorted order; a channel
        adds a voice only if its independence from every already-counted
        voice is certified INDEPENDENT. DEPENDENT pairs collapse, and —
        crucially — UNKNOWN pairs do not add a voice either: unknown
        independence is not independence."""
        counted: List[str] = []
        for ch in sorted(set(channels)):
            if not self.roots(ch):
                continue  # undeclared channel: not a countable voice
            if not self.ancestry_known(ch):
                continue  # unsurveyed ancestry: testimony cannot be certified as a voice
            if all(self.assess_independence(ch, c, physical=physical).status == INDEPENDENT
                   for c in counted):
                counted.append(ch)
        return len(counted)


@dataclass
class IndependenceAssessment:
    status: str                                # INDEPENDENT / DEPENDENT / UNKNOWN
    shared: List[Tuple[str, str]] = field(default_factory=list)  # (id, mechanism)
    reason: str = ""
    unknown_reason: Optional[str] = None       # UNKNOWN_UNSURVEYED / _INCOMPLETE / _CONFLICTING


@dataclass
class ProvenanceVerdict:
    node: int
    kind: str                       # LOCALISABLE / CORRELATED_CONFLICT /
                                    # PAIR_CONFLICT / SINGLE_CONFLICTED /
                                    # FALSE_UNANIMITY_RISK
    signs: Dict[str, Optional[int]]
    suspect_channel: Optional[str] = None      # only for LOCALISABLE
    common_roots: Set[str] = field(default_factory=set)  # suspected common cause
    effective_voices: int = 0                  # independent voices among decided channels
    # Localised common-cause *hypotheses* (component, mechanism) — derived
    # from the declared dependency model, never a proven fault.
    cause_hypotheses: List[Tuple[str, str]] = field(default_factory=list)
    independence_unknown: bool = False         # some ancestry unverifiable


class ProvenanceAwareChecker:
    """Consistency checking that refuses to count shared roots twice."""

    def __init__(self, provenance: ProvenanceGraph) -> None:
        self.prov = provenance
        self.base = ConsistencyChecker()

    def analyse(self, views: Sequence[ChannelView]) -> Tuple[List[ProvenanceVerdict], List[ProvenanceVerdict]]:
        """Returns (conflicts, unanimity_risks).

        conflicts: one verdict per discrepant node, reclassified with
        provenance. unanimity_risks: nodes where all decided channels
        agree but trace to a single root (agreement = one voice)."""
        by_name = {v.name: v for v in views}
        conflicts: List[ProvenanceVerdict] = []
        risks: List[ProvenanceVerdict] = []

        for d in self.base.compare(views):
            decided = [c for c, s in d.signs.items() if s is not None]
            voices = self.prov.effective_voices(decided)
            if d.kind == "MAJORITY_CONFLICT" and d.suspect_channel is not None:
                majority = [c for c in decided if c != d.suspect_channel]
                # Shared information root OR shared physical infrastructure
                # (same power supply / panel) both break the majority.
                shared = self.prov.shared_dependencies(majority[0], majority[1])
                if shared:
                    # The "majority" is one voice repeated. The odd
                    # channel may be the only healthy one; the suspects
                    # are localised common-cause hypotheses.
                    hyps = sorted(
                        [(r, INFORMATION) for r in self.prov.shared_roots(*majority)]
                        + list(self.prov.typed_physical_dependencies(majority[0])
                               & self.prov.typed_physical_dependencies(majority[1])))
                    conflicts.append(ProvenanceVerdict(
                        node=d.node, kind="CORRELATED_CONFLICT", signs=d.signs,
                        suspect_channel=None, common_roots=set(shared),
                        effective_voices=voices, cause_hypotheses=hyps))
                    continue
                conflicts.append(ProvenanceVerdict(
                    node=d.node, kind="LOCALISABLE", signs=d.signs,
                    suspect_channel=d.suspect_channel, effective_voices=voices))
            else:
                conflicts.append(ProvenanceVerdict(
                    node=d.node, kind=d.kind, signs=d.signs,
                    suspect_channel=d.suspect_channel, effective_voices=voices))

        # Unanimity risks: full agreement, >= 2 decided channels, 1 root.
        nodes = set()
        for v in views:
            nodes.update(v.values.keys())
        conflicted_nodes = {c.node for c in conflicts}
        for node in sorted(nodes):
            if node in conflicted_nodes:
                continue
            signs = {v.name: v.sign(node) for v in views}
            decided = {c: s for c, s in signs.items() if s is not None}
            if len(decided) < 2 or len(set(decided.values())) != 1:
                continue
            all_roots: Set[str] = set()
            for c in decided:
                all_roots |= self.prov.all_dependencies(c)
            voices = self.prov.effective_voices(list(decided))
            if voices <= 1:
                unknown = any(not self.prov.ancestry_known(c) for c in decided)
                risks.append(ProvenanceVerdict(
                    node=node, kind="FALSE_UNANIMITY_RISK", signs=signs,
                    common_roots=all_roots, effective_voices=voices,
                    cause_hypotheses=self.prov.common_cause_hypotheses(list(decided)),
                    independence_unknown=unknown))
        return conflicts, risks
