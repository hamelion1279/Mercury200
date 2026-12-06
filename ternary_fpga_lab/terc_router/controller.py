"""
Epistemic controller: Belnap knowledge state -> agent / router control signals.

The controller is deliberately *not* a text generator. It inspects the
tracked knowledge state for one query node and emits deterministic control
signals that a language model (or a depth/expert router inside one) can act
on:

    CONTINUE          query is decided (+1/-1) and untainted: answer may proceed
    ASK_FOR_DATA      query is Unknown: these ancestor nodes are the missing
                      premises worth asking about / measuring next
    REJECT_INFERENCE  query itself is Both or is downstream of a contradiction:
                      do not present a +/-1 conclusion for it
    ISOLATE_CONFLICT  contradiction exists but does not taint this query:
                      answer may proceed for healthy sub-graphs only, with the
                      listed nodes quarantined
    RECHECK_SOURCE    (attached to ISOLATE/REJECT) asserted source nodes that
                      feed the contradiction and should be re-measured first

Plus a compute directive for depth routing: recommended layer-group budget
and whether an extra pass ("repass") of the final group is worthwhile.
Priority: contradiction handling > unknown > decided.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional

from .belnap import (
    NUM_NODES,
    TRIT_CONTRADICTION,
    TRIT_FALSE,
    TRIT_TRUE,
    TRIT_UNKNOWN,
    BelnapSnapshot,
    BelnapTracker,
)


class ControlSignal(str, Enum):
    CONTINUE = "CONTINUE"
    ASK_FOR_DATA = "ASK_FOR_DATA"
    REJECT_INFERENCE = "REJECT_INFERENCE"
    ISOLATE_CONFLICT = "ISOLATE_CONFLICT"
    RECHECK_SOURCE = "RECHECK_SOURCE"


class DepthDirective(str, Enum):
    SHALLOW = "SHALLOW"    # exit after the first group(s)
    STANDARD = "STANDARD"  # normal full pass
    DEEP = "DEEP"          # use all groups
    REPASS = "REPASS"      # all groups + one extra pass of the final group


@dataclass
class ControllerDecision:
    signal: ControlSignal
    query_node: int
    query_trit: int
    allow_answer: bool
    ask_nodes: List[int] = field(default_factory=list)       # for ASK_FOR_DATA
    isolate_nodes: List[int] = field(default_factory=list)   # contradiction nodes
    recheck_nodes: List[int] = field(default_factory=list)   # sources feeding conflict
    depth: DepthDirective = DepthDirective.STANDARD
    recommended_groups: Optional[int] = None  # 1..num_groups if known
    repass: bool = False
    reason: str = ""


# Feature vector consumed by learned routers (see router.py). Fixed layout:
EPISTEMIC_FEATURE_NAMES = [
    "query_is_unknown",
    "query_is_true",
    "query_is_false",
    "query_is_contra",
    "frac_unknown_nodes",
    "frac_contra_nodes",
    "any_contradiction",
    "sweeps_norm",          # sweep_passes / 16, clipped to [0,1]
    "frac_decided_nodes",
    "query_tainted_by_contra",
]
EPISTEMIC_DIM = len(EPISTEMIC_FEATURE_NAMES)


def epistemic_features(
    snapshot: BelnapSnapshot,
    query_node: int,
    tracker: Optional[BelnapTracker] = None,
) -> List[float]:
    trit = snapshot.states[query_node]
    n = float(NUM_NODES)
    tainted = 0.0
    if tracker is not None and snapshot.contradiction_nodes:
        downstream = set()
        for c in snapshot.contradiction_nodes:
            downstream.update(tracker.descendants(c))
        tainted = 1.0 if (query_node in snapshot.contradiction_nodes or query_node in downstream) else 0.0
    decided = sum(1 for v in snapshot.states.values() if v in (TRIT_TRUE, TRIT_FALSE))
    return [
        1.0 if trit == TRIT_UNKNOWN else 0.0,
        1.0 if trit == TRIT_TRUE else 0.0,
        1.0 if trit == TRIT_FALSE else 0.0,
        1.0 if trit == TRIT_CONTRADICTION else 0.0,
        len(snapshot.unknown_nodes) / n,
        len(snapshot.contradiction_nodes) / n,
        1.0 if snapshot.any_contradiction else 0.0,
        min(snapshot.sweep_passes, 16) / 16.0,
        decided / n,
        tainted,
    ]


class EpistemicController:
    """Deterministic policy mapping a Belnap snapshot to control signals."""

    def __init__(self, num_groups: int = 4):
        self.num_groups = num_groups

    def decide(
        self,
        tracker: BelnapTracker,
        snapshot: BelnapSnapshot,
        query_node: int,
    ) -> ControllerDecision:
        trit = snapshot.states[query_node]
        contra = list(snapshot.contradiction_nodes)

        # Sources worth re-measuring: asserted nodes that are ancestors of
        # any contradiction node (they are the evidence feeding the conflict).
        recheck: List[int] = []
        if contra:
            anc: set = set()
            for c in contra:
                anc.update(tracker.ancestors(c))
            recheck = sorted(n for n in anc if n in tracker.facts)

        if contra:
            tainted_nodes = set(contra)
            for c in contra:
                tainted_nodes.update(tracker.descendants(c))
            if query_node in tainted_nodes and trit == TRIT_UNKNOWN:
                # Conflict sits in an evidence *channel* feeding the query,
                # but the query itself is simply undecided: quarantine the
                # channel and recheck its sources instead of rejecting.
                return ControllerDecision(
                    signal=ControlSignal.ISOLATE_CONFLICT,
                    query_node=query_node,
                    query_trit=trit,
                    allow_answer=False,
                    isolate_nodes=contra,
                    recheck_nodes=recheck,
                    depth=DepthDirective.REPASS,
                    recommended_groups=self.num_groups,
                    repass=True,
                    reason="contradiction confined to an evidence channel; "
                           "query undecided until the channel is rechecked",
                )
            if query_node in tainted_nodes:
                return ControllerDecision(
                    signal=ControlSignal.REJECT_INFERENCE,
                    query_node=query_node,
                    query_trit=trit,
                    allow_answer=False,
                    isolate_nodes=contra,
                    recheck_nodes=recheck,
                    depth=DepthDirective.REPASS,
                    recommended_groups=self.num_groups,
                    repass=True,
                    reason="query is Both or downstream of a contradiction node; "
                           "quarantine it and recheck its evidence sources",
                )
            return ControllerDecision(
                signal=ControlSignal.ISOLATE_CONFLICT,
                query_node=query_node,
                query_trit=trit,
                allow_answer=(trit in (TRIT_TRUE, TRIT_FALSE)),
                isolate_nodes=contra,
                recheck_nodes=recheck,
                depth=DepthDirective.REPASS,
                recommended_groups=self.num_groups,
                repass=True,
                reason="contradiction is confined to an unrelated sub-graph; "
                       "healthy nodes remain answerable (no explosion)",
            )

        if trit == TRIT_UNKNOWN:
            # Askable = unknown ancestors that no rule can derive (leaf
            # premises). Unknown *derived* nodes resolve themselves once
            # their own premises arrive, so asking about them is wasted.
            derivable = {r.dst for r in tracker.rules}
            ask = sorted(
                n for n in tracker.ancestors(query_node)
                if snapshot.states[n] == TRIT_UNKNOWN and n not in derivable
            )
            return ControllerDecision(
                signal=ControlSignal.ASK_FOR_DATA,
                query_node=query_node,
                query_trit=trit,
                allow_answer=False,
                ask_nodes=ask,
                depth=DepthDirective.DEEP,
                recommended_groups=self.num_groups,
                repass=False,
                reason="query undecided; listed unknown ancestors are the "
                       "missing premises to request next",
            )

        # Decided and untainted. Shallower proof => shallower compute is enough.
        groups = max(1, min(self.num_groups, snapshot.sweep_passes))
        return ControllerDecision(
            signal=ControlSignal.CONTINUE,
            query_node=query_node,
            query_trit=trit,
            allow_answer=True,
            depth=DepthDirective.SHALLOW if groups <= 1 else DepthDirective.STANDARD,
            recommended_groups=groups,
            repass=False,
            reason=f"query decided in {snapshot.sweep_passes} sweep(s); "
                   f"{groups} layer group(s) recommended",
        )
