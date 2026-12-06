"""
TriChannel consistency: Word / Thought / Image as three representations
of one situation — deliberately separate from Belnap evidence logic.

  WORD    (Слово)  : what is asserted — textual claims / proposals.
  THOUGHT (Мысль)  : what follows — the Belnap rule graph (TERC tracker)
                     over validated telemetry; this is where the four-valued
                     evidence state lives.
  IMAGE   (Образ)  : what the world model shows — an independent model /
                     observation modality (e.g. thermal model, shaft /
                     flow signals) estimating the same propositions from
                     physics, not from text or contact-sensor telemetry.

The checker compares the three views per proposition. A disagreement is
not TRUE/FALSE error: it is a *localised inconsistency* between
representations. With a 2-vs-1 pattern the odd channel is the suspect;
with 1-vs-1 the node is localised but the channel is undetermined.
A suspect telemetry node can be quarantined: the Thought graph is then
rebuilt without that node's evidence (source quarantine by rebuild —
the Belnap tracker itself stays monotonic and append-only).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .belnap import BelnapTracker, Rule, TRIT_CONTRADICTION, TRIT_FALSE, TRIT_TRUE, TRIT_UNKNOWN

WORD, THOUGHT, IMAGE = "WORD", "THOUGHT", "IMAGE"
CHANNELS = (WORD, THOUGHT, IMAGE)


def trit_sign(trit: int) -> Optional[int]:
    """Decided sign of a trit (+1/-1), or None for Unknown/Both (abstain)."""
    if trit == TRIT_TRUE:
        return +1
    if trit == TRIT_FALSE:
        return -1
    return None


@dataclass
class ChannelView:
    name: str                       # WORD / THOUGHT / IMAGE
    values: Dict[int, int]          # node -> Belnap trit (may be partial)

    def sign(self, node: int) -> Optional[int]:
        if node not in self.values:
            return None
        return trit_sign(self.values[node])


@dataclass
class Discrepancy:
    node: int
    signs: Dict[str, Optional[int]]  # channel -> decided sign or None
    suspect_channel: Optional[str]   # odd channel in a 2-vs-1 pattern, else None
    kind: str                        # MAJORITY_CONFLICT / PAIR_CONFLICT / SINGLE_CONFLICTED


class ConsistencyChecker:
    """Per-node cross-channel consistency. Pure function of the 3 views."""

    def compare(self, views: Sequence[ChannelView]) -> List[Discrepancy]:
        nodes = set()
        for v in views:
            nodes.update(v.values.keys())
        out: List[Discrepancy] = []
        for node in sorted(nodes):
            signs = {v.name: v.sign(node) for v in views}
            decided = {c: s for c, s in signs.items() if s is not None}
            # A channel reporting Both on its own is already conflicted.
            both_channels = [v.name for v in views if v.values.get(node) == TRIT_CONTRADICTION]
            if len(set(decided.values())) <= 1 and not both_channels:
                continue  # all decided channels agree (or too little info)
            suspect: Optional[str] = None
            kind = "PAIR_CONFLICT"
            if both_channels and len(decided) == 0:
                kind = "SINGLE_CONFLICTED"
                suspect = both_channels[0]
            elif len(decided) == 3:
                # 2-vs-1 (cannot be 1-1-1 with binary signs): odd one out.
                plus = [c for c, s in decided.items() if s == +1]
                minus = [c for c, s in decided.items() if s == -1]
                if len(plus) == 1:
                    suspect = plus[0]
                elif len(minus) == 1:
                    suspect = minus[0]
                kind = "MAJORITY_CONFLICT"
            out.append(Discrepancy(node=node, signs=signs,
                                   suspect_channel=suspect, kind=kind))
        return out


def rebuild_tracker_without(
    rules: Sequence[Rule],
    facts: Dict[int, int],
    exclude_nodes: set,
) -> BelnapTracker:
    """Fresh tracker with the same rules/facts minus quarantined nodes.

    Quarantine-by-rebuild keeps the core tracker monotonic: retraction is
    a host-level revision operation, not a graph mutation."""
    tr = BelnapTracker()
    for r in rules:
        tr.add_rule(r)
    for node, trit in facts.items():
        if node in exclude_nodes:
            continue
        if trit & TRIT_TRUE:
            tr.assert_fact(node, True)
        if trit & TRIT_FALSE:
            tr.assert_fact(node, False)
    return tr
