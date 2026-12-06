"""
Pure-Python Belnap four-valued epistemic tracker.

Semantics are intentionally identical to the synthesised RTL core
(`rtl/terc16_bram_core.v`): per node a 2-bit trit (bit0 = positive rail,
bit1 = negative rail):

    0b00 Unknown (Neither)   0b01 True (+1)   0b10 False (-1)   0b11 Both (bottom)

Rules are evaluated sequentially, one rule at a time, sweep after sweep,
until a fixpoint. Within one rule evaluation, forward (Modus Ponens) and
contrapositive (Modus Tollens) conclusions are both computed from the state
at the start of that rule and OR-ed in (evidence rails only accumulate).

This module is the Python reference / prototype of the TERC controller's
knowledge state. It is cross-validated against the CXXRTL RTL model in
`sim/test_terc_controller.py` (when `build_hw/libterc16_bram.so` exists).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

TRIT_UNKNOWN = 0b00
TRIT_TRUE = 0b01
TRIT_FALSE = 0b10
TRIT_CONTRADICTION = 0b11

NUM_NODES = 16
MAX_RULES = 32


@dataclass(frozen=True)
class Rule:
    src1: int
    src1_is_true: bool          # premise requires the +1 rail (else the -1 rail)
    dst: int
    dst_is_true: bool           # conclusion trit polarity
    src2: Optional[int] = None  # optional second conjunct
    src2_is_true: bool = True

    def premises(self) -> List[int]:
        ps = [self.src1]
        if self.src2 is not None:
            ps.append(self.src2)
        return ps


@dataclass
class BelnapSnapshot:
    states: Dict[int, int]
    contradiction_nodes: List[int]
    unknown_nodes: List[int]
    any_contradiction: bool
    sweep_passes: int

    def trit(self, node: int) -> int:
        return self.states[node]


class BelnapTracker:
    """Reference implementation of the TERC knowledge-state tracker."""

    def __init__(self) -> None:
        self.rules: List[Rule] = []
        self.facts: Dict[int, int] = {}  # node -> asserted trit (01 or 10)

    # -- knowledge-base construction --------------------------------------
    def clear(self) -> None:
        self.rules.clear()
        self.facts.clear()

    def add_rule(self, rule: Rule) -> int:
        if len(self.rules) >= MAX_RULES:
            raise ValueError("rule capacity (32) exceeded")
        self.rules.append(rule)
        return len(self.rules) - 1

    def assert_fact(self, node: int, is_true: bool) -> None:
        if not 0 <= node < NUM_NODES:
            raise ValueError("node must be 0..15")
        trit = TRIT_TRUE if is_true else TRIT_FALSE
        self.facts[node] = self.facts.get(node, TRIT_UNKNOWN) | trit

    # -- inference ---------------------------------------------------------
    def run(self) -> BelnapSnapshot:
        state: List[int] = [TRIT_UNKNOWN] * NUM_NODES
        for node, trit in self.facts.items():
            state[node] = state[node] | trit

        sweeps = 0
        while True:
            sweeps += 1
            changed_any = False
            for rule in self.rules:
                before = list(state)
                self._apply_rule(state, rule)
                if state != before:
                    changed_any = True
            if not changed_any:
                break
            if sweeps > 64:  # defensive; monotone rail-OR always terminates
                raise RuntimeError("fixpoint not reached")

        states = {i: state[i] for i in range(NUM_NODES)}
        contra = [i for i in range(NUM_NODES) if state[i] == TRIT_CONTRADICTION]
        unknown = [i for i in range(NUM_NODES) if state[i] == TRIT_UNKNOWN]
        return BelnapSnapshot(
            states=states,
            contradiction_nodes=contra,
            unknown_nodes=unknown,
            any_contradiction=bool(contra),
            sweep_passes=sweeps,
        )

    @staticmethod
    def _apply_rule(state: List[int], rule: Rule) -> None:
        start = list(state)

        def rail(node: int, is_true: bool) -> bool:
            trit = start[node]
            return bool(trit & TRIT_TRUE) if is_true else bool(trit & TRIT_FALSE)

        effect = TRIT_TRUE if rule.dst_is_true else TRIT_FALSE
        contra_effect = TRIT_FALSE if rule.dst_is_true else TRIT_TRUE

        # Forward Modus Ponens.
        if rail(rule.src1, rule.src1_is_true) and (
            rule.src2 is None or rail(rule.src2, rule.src2_is_true)
        ):
            state[rule.dst] = state[rule.dst] | effect

        # Contrapositive (Modus Tollens): dst carries the opposite rail.
        if rail(rule.dst, not rule.dst_is_true):
            if rule.src2 is None:
                neg = TRIT_FALSE if rule.src1_is_true else TRIT_TRUE
                state[rule.src1] = state[rule.src1] | neg
            else:
                if rail(rule.src1, rule.src1_is_true):
                    neg2 = TRIT_FALSE if rule.src2_is_true else TRIT_TRUE
                    state[rule.src2] = state[rule.src2] | neg2  # type: ignore[arg-type]
                if rail(rule.src2, rule.src2_is_true):
                    neg1 = TRIT_FALSE if rule.src1_is_true else TRIT_TRUE
                    state[rule.src1] = state[rule.src1] | neg1
        _ = contra_effect  # (polarity bookkeeping documented above)

    # -- graph queries used by the controller ------------------------------
    def ancestors(self, node: int) -> List[int]:
        """All nodes that can influence `node` through rule premises (BFS)."""
        seen: List[int] = []
        visited = set()
        queue = [node]
        while queue:
            cur = queue.pop(0)
            for rule in self.rules:
                if rule.dst == cur:
                    for p in rule.premises():
                        if p not in visited and p != node:
                            visited.add(p)
                            seen.append(p)
                            queue.append(p)
        return seen

    def descendants(self, node: int) -> List[int]:
        seen: List[int] = []
        visited = set()
        queue = [node]
        while queue:
            cur = queue.pop(0)
            for rule in self.rules:
                if cur in rule.premises() and rule.dst not in visited and rule.dst != node:
                    visited.add(rule.dst)
                    seen.append(rule.dst)
                    queue.append(rule.dst)
        return seen
