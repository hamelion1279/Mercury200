"""
Tests for the TERC epistemic controller + Qwen3 routing integration.

Layers of evidence (kept strictly separate):
  1. Controller policy unit checks on the pure-Python Belnap tracker.
  2. Cross-validation of the Python tracker against the CXXRTL RTL model of
     the FPGA core on random small graphs (only if
     `build_hw/libterc16_bram.so` has been built; skipped otherwise).
  3. Structural integration on a *randomly initialised tiny Qwen3*
     (genuine Qwen3 code path, untrained weights): grouping, early exit,
     repass, frozen-backbone router gradients. This proves the architecture
     wiring, NOT model quality — no pretrained weights are available in
     this environment (Hugging Face unreachable from the sandbox).

Usage:
    PYTHONPATH=. /tmp/exp_venv/bin/python3 ternary_fpga_lab/sim/test_terc_controller.py
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

from ternary_fpga_lab.terc_router import (
    BelnapTracker,
    ControlSignal,
    EpistemicController,
    Rule,
    epistemic_features,
    EPISTEMIC_FEATURE_NAMES,
)


def check(cond: bool, label: str) -> None:
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    if not cond:
        raise AssertionError(label)


def test_controller_policy() -> None:
    print("== 1. Controller policy (Python Belnap tracker) ==")
    tr = BelnapTracker()
    tr.add_rule(Rule(0, True, 2, True, src2=1, src2_is_true=True))
    tr.add_rule(Rule(2, True, 3, True))
    tr.add_rule(Rule(4, True, 5, True))
    tr.assert_fact(0, True)
    tr.assert_fact(4, True)
    ctl = EpistemicController(num_groups=4)

    d = ctl.decide(tr, tr.run(), 3)
    check(d.signal == ControlSignal.ASK_FOR_DATA and d.ask_nodes == [1] and not d.allow_answer,
          "missing premise -> ASK_FOR_DATA([1])")

    tr.assert_fact(1, True)
    d = ctl.decide(tr, tr.run(), 3)
    check(d.signal == ControlSignal.CONTINUE and d.allow_answer,
          "decided query -> CONTINUE")

    tr.add_rule(Rule(6, True, 2, False))
    tr.assert_fact(6, True)
    snap = tr.run()
    d3 = ctl.decide(tr, snap, 3)
    d5 = ctl.decide(tr, snap, 5)
    check(d3.signal == ControlSignal.REJECT_INFERENCE and not d3.allow_answer and d3.repass,
          "tainted query -> REJECT_INFERENCE + repass")
    check(d5.signal == ControlSignal.ISOLATE_CONFLICT and d5.allow_answer and 2 in d5.isolate_nodes,
          "healthy query under unrelated conflict -> ISOLATE_CONFLICT, answer allowed")
    check(len(d5.recheck_nodes) > 0, "recheck sources attached to conflict decision")
    feats = epistemic_features(snap, 3, tr)
    check(len(feats) == len(EPISTEMIC_FEATURE_NAMES) and feats[3] == 0.0 and feats[9] == 1.0,
          "epistemic feature vector: query tainted flag set")


def test_tracker_vs_rtl(num_graphs: int = 150, seed: int = 7) -> None:
    print("== 2. Python tracker vs CXXRTL FPGA core (random graphs) ==")
    so = Path("build_hw/libterc16_bram.so")
    if not so.exists():
        print("  [SKIP] build_hw/libterc16_bram.so not built (run hw/build_and_test.sh + reproduce stage 2)")
        return
    from ternary_fpga_lab.sim.fpga_driver import Terc16FpgaDriver

    rng = random.Random(seed)
    drv = Terc16FpgaDriver(str(so))
    mismatches = 0
    try:
        for g in range(num_graphs):
            n_rules = rng.randint(1, 6)
            rules = []
            tr = BelnapTracker()
            drv.clear_all()
            for _ in range(n_rules):
                src1 = rng.randrange(8)
                src2 = rng.randrange(8) if rng.random() < 0.4 else None
                dst = rng.randrange(8)
                r = Rule(src1, rng.random() < 0.75, dst, rng.random() < 0.75,
                         src2=src2, src2_is_true=rng.random() < 0.75)
                rules.append(r)
                tr.add_rule(r)
                drv.add_rule(r.src1, r.src1_is_true, r.dst, r.dst_is_true,
                             src2=r.src2, src2_is_true=r.src2_is_true)
            for node in rng.sample(range(8), rng.randint(0, 4)):
                val = rng.random() < 0.7
                tr.assert_fact(node, val)
                drv.assert_fact(node, val)
            py = tr.run()
            hw = drv.run_inference()
            if py.states != hw.states:
                mismatches += 1
                print(f"    graph {g}: PY {py.states} != HW {hw.states}")
    finally:
        drv.close()
    check(mismatches == 0, f"Python tracker == RTL states on {num_graphs} random graphs")


def test_qwen3_structure() -> None:
    print("== 3. Qwen3 structural integration (random weights, no quality claims) ==")
    import torch

    from ternary_fpga_lab.terc_router.hf_qwen_terc import build_tiny_qwen3_for_structure_test

    w = build_tiny_qwen3_for_structure_test()
    counts = w.count_parameters()
    check(counts["backbone"] > 2_000_000 and 0 < counts["routers"] < 20_000,
          f"tiny Qwen3 backbone {counts['backbone']:,} params + routers {counts['routers']:,}")

    x = torch.randint(0, 512, (2, 16))
    epi = torch.zeros(2, 10)
    with torch.no_grad():
        logits_full, tr_full = w(x, epistemic=epi, force_groups=4)
        logits_1, tr_1 = w(x, epistemic=epi, force_groups=1)
        _, tr_rep = w(x, epistemic=epi, force_groups=4, repass_last_group=True)
        _, tr_auto = w(x, epistemic=epi)
    check(logits_full.shape == (2, 16, 512), "logits shape preserved")
    check(tr_1.layers_executed == 2 and tr_full.layers_executed == 8,
          "force_groups controls executed layers (2 vs 8)")
    check(tr_rep.layers_executed == 10 and tr_rep.repasses == 1,
          "repass adds one final-group pass (10 layers)")
    check(1 <= tr_auto.layers_executed <= 8, "router-gated path executes a valid depth")

    frozen = w.freeze_backbone()
    w.train()
    # Hard exit decisions are non-differentiable, so (as in this prototype's
    # training protocol) routers learn from a *supervised* router loss, not
    # from the LM loss. Router-Tuning instead uses a straight-through
    # estimator for end-to-end training; STE is future work here.
    pooled = torch.randn(2, w.config.hidden_size)
    gate_logits = w.routers(0, pooled, epi)
    gate_logits.pow(2).mean().backward()
    n_grad = sum(1 for p in w.router_parameters() if p.grad is not None and p.grad.abs().sum() > 0)
    check(frozen > 2_000_000 and n_grad > 0,
          "backbone frozen; routers trainable via supervised router loss")


if __name__ == "__main__":
    test_controller_policy()
    test_tracker_vs_rtl()
    test_qwen3_structure()
    print("\nALL TERC CONTROLLER TESTS PASSED")
    sys.exit(0)
