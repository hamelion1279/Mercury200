"""
Decisive experiment: same text, changing external epistemic state.

Design (paired counterfactuals):
  Every scenario has ONE fixed token sequence (rules + initial facts +
  query, e.g. "pump on, pressure ok, temperature sensor ok, is it safe?").
  Four variants then differ ONLY in external evidence updates applied to
  the Belnap/FPGA tracker — the text (and therefore the LM hidden state h)
  is bit-identical across the four variants:

    A  no update            -> query Unknown        -> intent ASK_FOR_DATA
    B  decisive sensor read -> query decided (+/-)  -> intent CONTINUE
    C  conflicting readings -> query is Both        -> intent REJECT_INFERENCE
    D  sensor declared bad  -> channel conflict,    -> intent ISOLATE_CONFLICT
                               query undecided

  The router sees r = Router(h, e) with h = Transformer(text) and
  e = TERC epistemic features. Ablations: (i) router without e — it sees
  identical h for all four variants and *cannot* separate them;
  (ii) router with e shuffled across variants at test time — destroys the
  pairing and proves the gain comes from the actual external state, not
  from extra parameters. The deterministic EpistemicController (whose
  outputs are NOT the training labels; labels are scenario intent) is the
  symbolic reference.

Metrics: action accuracy (overall/per variant), ASK-node F1, repass
accuracy, paired decision sensitivity, independent-subsystem (aux)
preservation, and reaction latency (FPGA RTL cycles via CXXRTL + router
CPU latency). Scope: tiny trained encoder (backbone from the previous
experiment, frozen) — no Qwen3 weights are available in this sandbox;
the same heads attach to TercControlledLM pooled states unchanged.

Usage:
    PYTHONPATH=. /tmp/exp_venv/bin/python3 -u ternary_fpga_lab/experiments/run_state_change_experiment.py
"""
from __future__ import annotations

import json
import random
import statistics
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from ternary_fpga_lab.terc_router import (
    BelnapTracker,
    EpistemicController,
    Rule,
    epistemic_features,
)
from ternary_fpga_lab.experiments.run_terc_router_experiment import (
    GroupedClassifier,
    collate as static_collate,
    gen_dataset,
)

ACTIONS = ["CONTINUE", "ASK_FOR_DATA", "REJECT_INFERENCE", "ISOLATE_CONFLICT"]
ACT = {a: i for i, a in enumerate(ACTIONS)}
PAD, T_RULE, T_FACT, T_QUERY, T_IMP, T_AND = 0, 1, 2, 3, 4, 5


def node_tok(node: int, is_true: bool) -> int:
    return (6 + node) if is_true else (22 + node)


# ---------------------------------------------------------------------------
# Paired scenario generator
# ---------------------------------------------------------------------------
@dataclass
class Variant:
    name: str
    tracker: BelnapTracker
    epi: List[float]
    intent: int
    ask_nodes: Set[int]
    repass: bool
    query_trit: int
    aux_trit: int
    controller_action: int
    controller_ask: Set[int] = field(default_factory=set)


@dataclass
class Scenario:
    tokens: List[int]
    variants: List[Variant]  # [A, B, C, D]


def build_scenario(rng: random.Random) -> Scenario:
    pwr, press, sens, read, haz, safe, vib, aux, ready, spare = rng.sample(range(16), 10)
    danger_pos = rng.random() < 0.5  # mirror the hazard polarity across scenarios

    rules = [
        Rule(sens, True, haz, danger_pos, src2=read, src2_is_true=True),    # sensor ok & reading high -> hazard
        Rule(sens, True, haz, not danger_pos, src2=read, src2_is_true=False),  # sensor ok & reading low -> no hazard
        Rule(pwr, True, ready, True, src2=press, src2_is_true=True),
        Rule(ready, True, safe, True, src2=haz, src2_is_true=not danger_pos),
        Rule(haz, danger_pos, safe, False),
        Rule(vib, True, aux, True),
    ]
    # A random asserted distractor fact on a spare node (text noise).
    distractor_node = spare
    text_facts = [(pwr, True), (press, True), (sens, True), (vib, True), (distractor_node, True)]
    rng.shuffle(rules)

    def make_tracker(updates: Sequence[Tuple[int, bool]]) -> BelnapTracker:
        tr = BelnapTracker()
        for r in rules:
            tr.add_rule(r)
        for n, v in text_facts:
            tr.assert_fact(n, v)
        for n, v in updates:
            tr.assert_fact(n, v)
        return tr

    ctl = EpistemicController(num_groups=4)
    sig2act = {
        "CONTINUE": ACT["CONTINUE"],
        "ASK_FOR_DATA": ACT["ASK_FOR_DATA"],
        "REJECT_INFERENCE": ACT["REJECT_INFERENCE"],
        "ISOLATE_CONFLICT": ACT["ISOLATE_CONFLICT"],
    }
    variant_defs = [
        ("A_no_update", [], ACT["ASK_FOR_DATA"], {read}, False),
        ("B_decisive", [(read, rng.random() < 0.5)], ACT["CONTINUE"], set(), False),
        ("C_conflict", [(read, True), (read, False)], ACT["REJECT_INFERENCE"], set(), True),
        ("D_sensor_fault", [(sens, False)], ACT["ISOLATE_CONFLICT"], set(), True),
    ]
    variants: List[Variant] = []
    for name, updates, intent, ask, repass in variant_defs:
        tr = make_tracker(updates)
        snap = tr.run()
        dec = ctl.decide(tr, snap, safe)
        variants.append(Variant(
            name=name,
            tracker=tr,
            epi=epistemic_features(snap, safe, tr),
            intent=intent,
            ask_nodes=ask,
            repass=repass,
            query_trit=snap.states[safe],
            aux_trit=snap.states[aux],
            controller_action=sig2act[dec.signal.value],
            controller_ask=set(dec.ask_nodes),
        ))

    tokens: List[int] = []
    for r in rules:
        tokens += [T_RULE, node_tok(r.src1, r.src1_is_true)]
        if r.src2 is not None:
            tokens += [T_AND, node_tok(r.src2, r.src2_is_true)]
        tokens += [T_IMP, node_tok(r.dst, r.dst_is_true)]
    for n, v in text_facts:
        tokens += [T_FACT, node_tok(n, v)]
    tokens += [T_QUERY, node_tok(safe, True)]
    return Scenario(tokens=tokens, variants=variants)


# ---------------------------------------------------------------------------
# Encoder (frozen) + action router heads
# ---------------------------------------------------------------------------
def get_encoder(device: str) -> GroupedClassifier:
    model = GroupedClassifier().to(device)
    cache = Path("/tmp/terc_grouped_backbone.pt")
    if cache.exists():
        model.load_state_dict(torch.load(cache, map_location=device))
        print(f"[encoder] loaded frozen backbone cache {cache}")
    else:
        print("[encoder] no cache: training backbone briefly on static tasks...")
        data = gen_dataset(4000, seed=999)
        opt = torch.optim.AdamW(model.parameters(), lr=2e-3)
        for ep in range(3):
            random.Random(ep).shuffle(data)
            model.train()
            for i in range(0, len(data), 256):
                b = static_collate(data[i : i + 256], device)
                pooled = model.pooled_after_groups(b)
                loss = F.cross_entropy(model.logits_from_pooled(pooled), b["y"])
                opt.zero_grad(); loss.backward(); opt.step()
        torch.save(model.state_dict(), cache)
    model.eval()
    for p in model.parameters():
        p.requires_grad = False
    return model


def collate_tokens(token_lists: List[List[int]], device: str) -> Dict[str, torch.Tensor]:
    maxlen = max(len(t) for t in token_lists)
    x = torch.zeros(len(token_lists), maxlen, dtype=torch.long)
    pad = torch.ones(len(token_lists), maxlen, dtype=torch.bool)
    for i, t in enumerate(token_lists):
        x[i, : len(t)] = torch.tensor(t)
        pad[i, : len(t)] = False
    return {"x": x.to(device), "pad": pad.to(device)}


@torch.no_grad()
def encode_all(encoder: GroupedClassifier, scenarios: List[Scenario], device: str) -> torch.Tensor:
    hs = []
    for i in range(0, len(scenarios), 256):
        b = collate_tokens([s.tokens for s in scenarios[i : i + 256]], device)
        hs.append(encoder.pooled_after_groups(b).cpu())
    return torch.cat(hs)


class ActionRouter(nn.Module):
    def __init__(self, hidden_dim: int = 64, epi_dim: int = 10, use_epi: bool = True):
        super().__init__()
        self.use_epi = use_epi
        in_dim = hidden_dim + (epi_dim if use_epi else 0)
        self.trunk = nn.Sequential(nn.Linear(in_dim, 64), nn.ReLU())
        self.action_head = nn.Linear(64, 4)
        self.ask_head = nn.Linear(64, 16)
        self.repass_head = nn.Linear(64, 1)

    def forward(self, h: torch.Tensor, epi: Optional[torch.Tensor]):
        x = torch.cat([h, epi], dim=-1) if self.use_epi else h
        z = self.trunk(x)
        return self.action_head(z), self.ask_head(z), self.repass_head(z).squeeze(-1)


def flatten(scenarios: List[Scenario], hs: torch.Tensor, device: str):
    """One training row per (scenario, variant); h repeated across variants."""
    H, E, Y, ASK, REP = [], [], [], [], []
    for si, s in enumerate(scenarios):
        for v in s.variants:
            H.append(hs[si])
            E.append(torch.tensor(v.epi))
            Y.append(v.intent)
            ask = torch.zeros(16)
            for n in v.ask_nodes:
                ask[n] = 1.0
            ASK.append(ask)
            REP.append(1.0 if v.repass else 0.0)
    return (torch.stack(H).to(device), torch.stack(E).to(device),
            torch.tensor(Y, device=device), torch.stack(ASK).to(device),
            torch.tensor(REP, device=device))


def train_router(scenarios: List[Scenario], hs: torch.Tensor, use_epi: bool,
                 device: str, epochs: int = 30, seed: int = 0) -> ActionRouter:
    torch.manual_seed(seed)
    router = ActionRouter(use_epi=use_epi).to(device)
    H, E, Y, ASK, REP = flatten(scenarios, hs, device)
    opt = torch.optim.AdamW(router.parameters(), lr=3e-3, weight_decay=1e-4)
    n = len(Y)
    for ep in range(epochs):
        perm = torch.randperm(n, device=device)
        for i in range(0, n, 256):
            idx = perm[i : i + 256]
            a_logits, ask_logits, rep_logits = router(H[idx], E[idx] if use_epi else None)
            loss = (F.cross_entropy(a_logits, Y[idx])
                    + 0.5 * F.binary_cross_entropy_with_logits(ask_logits, ASK[idx])
                    + 0.5 * F.binary_cross_entropy_with_logits(rep_logits, REP[idx]))
            opt.zero_grad(); loss.backward(); opt.step()
    router.eval()
    return router


@torch.no_grad()
def eval_router(router: ActionRouter, scenarios: List[Scenario], hs: torch.Tensor,
                device: str, shuffle_epi: bool = False) -> dict:
    H, E, Y, ASK, REP = flatten(scenarios, hs, device)
    if shuffle_epi:
        # Rotate epi vectors within each scenario's 4 variants (same text!).
        E = E.view(len(scenarios), 4, -1).roll(1, dims=1).reshape_as(E)
    a_logits, ask_logits, rep_logits = router(H, E if router.use_epi else None)
    pred = a_logits.argmax(-1).cpu()
    y = Y.cpu()
    ask_pred = (torch.sigmoid(ask_logits) > 0.5).cpu()
    ask_true = ASK.cpu() > 0.5
    rep_pred = (torch.sigmoid(rep_logits) > 0.5).cpu()
    rep_true = REP.cpu() > 0.5

    per_variant = {}
    names = ["A_no_update", "B_decisive", "C_conflict", "D_sensor_fault"]
    pred_by_variant = pred.view(len(scenarios), 4)
    for vi, nm in enumerate(names):
        sel = [i * 4 + vi for i in range(len(scenarios))]
        per_variant[nm] = round(100.0 * float((pred[sel] == y[sel]).float().mean()), 2)

    # ASK-node F1 on samples whose intent is ASK (variant A rows).
    a_rows = [i * 4 + 0 for i in range(len(scenarios))]
    tp = float((ask_pred[a_rows] & ask_true[a_rows]).sum())
    fp = float((ask_pred[a_rows] & ~ask_true[a_rows]).sum())
    fn = float((~ask_pred[a_rows] & ask_true[a_rows]).sum())
    ask_f1 = round(2 * tp / max(2 * tp + fp + fn, 1.0), 4)

    sensitivity = float((pred_by_variant != pred_by_variant[:, :1]).any(dim=1).float().mean())
    return {
        "action_acc_pct": round(100.0 * float((pred == y).float().mean()), 2),
        "per_variant_pct": per_variant,
        "ask_node_f1_on_A": ask_f1,
        "repass_acc_pct": round(100.0 * float((rep_pred == rep_true).float().mean()), 2),
        "paired_decision_sensitivity": round(sensitivity, 4),
    }


# ---------------------------------------------------------------------------
# FPGA reaction latency (CXXRTL RTL model; skip if the .so is not built)
# ---------------------------------------------------------------------------
def fpga_latency(scenarios: List[Scenario], device_so: str = "build_hw/libterc16_bram.so") -> Optional[dict]:
    so = Path(device_so)
    if not so.exists():
        print("  [skip] libterc16_bram.so not built; FPGA latency not measured")
        return None
    from ternary_fpga_lab.sim.fpga_driver import Terc16FpgaDriver

    drv = Terc16FpgaDriver(str(so))
    cycles_list, wall_us = [], []
    try:
        for s in scenarios[:30]:
            base = s.variants[0].tracker  # rules + text facts, no update
            drv.clear_all()
            for r in base.rules:
                drv.add_rule(r.src1, r.src1_is_true, r.dst, r.dst_is_true,
                             src2=r.src2, src2_is_true=r.src2_is_true)
            for n, trit in base.facts.items():
                drv.assert_fact(n, bool(trit & 1))
                if trit & 2:
                    drv.assert_fact(n, False)
            drv.run_inference()
            # Apply variant C update (conflicting readings) and re-run.
            # Recover the reading node from the ASK set of variant A.
            read_node = next(iter(s.variants[0].ask_nodes))
            drv.assert_fact(read_node, True)
            drv.assert_fact(read_node, False)
            t0 = time.perf_counter()
            snap = drv.run_inference()
            wall_us.append((time.perf_counter() - t0) * 1e6)
            cycles_list.append(snap.hw_clk_cycles)
    finally:
        drv.close()
    med_cycles = float(statistics.median(cycles_list))
    return {
        "median_hw_clk_cycles_update_to_fixpoint": med_cycles,
        "median_cxxrtl_python_call_us": round(float(statistics.median(wall_us)), 1),
        "estimated_silicon_us_at_17p31mhz": round(med_cycles / 17.31, 2),
        "note": "CXXRTL is RTL simulation; silicon time is cycles / estimated Fmax from stage 2 (not a board measurement).",
    }


def main() -> None:
    torch.set_num_threads(2)
    device = "cpu"
    out_dir = Path("ternary_fpga_lab/results")
    print("[data] building paired scenarios (same text x 4 external states)...")
    train_s = [build_scenario(random.Random(1000 + i)) for i in range(900)]
    test_s = [build_scenario(random.Random(5000 + i)) for i in range(300)]
    # Sanity: texts identical within pairs, intents as designed, aux preserved.
    aux_preserved = sum(
        1 for s in test_s if len({v.aux_trit for v in s.variants}) == 1 and s.variants[0].aux_trit == 1
    )
    ctl_agree = float(np.mean([
        v.controller_action == v.intent for s in test_s for v in s.variants
    ]))
    print(f"       aux subsystem preserved in {aux_preserved}/{len(test_s)} scenarios; "
          f"controller-vs-intent agreement {100*ctl_agree:.1f}%")

    encoder = get_encoder(device)
    h_train = encode_all(encoder, train_s, device)
    h_test = encode_all(encoder, test_s, device)

    print("[train] routers: with epi / without epi (same protocol)...")
    r_epi = train_router(train_s, h_train, use_epi=True, device=device)
    r_no = train_router(train_s, h_train, use_epi=False, device=device)

    print("[eval] held-out paired test (300 scenarios x 4 variants)...")
    res = {
        "router_epi": eval_router(r_epi, test_s, h_test, device),
        "router_no_epi": eval_router(r_no, test_s, h_test, device),
        "router_epi_shuffled_at_test": eval_router(r_epi, test_s, h_test, device, shuffle_epi=True),
        "controller_symbolic": {
            "action_acc_pct": round(100.0 * ctl_agree, 2),
            "ask_exact_match_on_A_pct": round(100.0 * float(np.mean([
                s.variants[0].controller_ask == s.variants[0].ask_nodes for s in test_s
            ])), 2),
            "note": "deterministic EpistemicController vs scenario intent (not trained). "
                    "The learned ask-head gets F1=0 from pooled features (node identity is "
                    "not recoverable from a pooled vector); exact ask lists are a symbolic "
                    "controller output, not something the router should have to learn.",
        },
        "constant_continue_baseline_pct": 25.0,
    }
    for k, v in res.items():
        if isinstance(v, dict) and "action_acc_pct" in v:
            print(f"       {k:30s} action_acc={v['action_acc_pct']:6.2f}%  "
                  f"sensitivity={v.get('paired_decision_sensitivity', '-')}  askF1={v.get('ask_node_f1_on_A', '-')}")

    # Router CPU latency (batch=1 forwards on this machine).
    H1, E1, *_ = flatten(test_s[:64], h_test[:64], device)
    times = []
    with torch.no_grad():
        for i in range(64):
            t0 = time.perf_counter()
            r_epi(H1[i : i + 1], E1[i : i + 1])
            times.append((time.perf_counter() - t0) * 1e3)
    router_ms = float(statistics.median(times))

    fpga = fpga_latency(test_s)
    payload = {
        "scope": "Paired counterfactuals: identical text per scenario, only external tracker "
                 "state varies. Frozen tiny encoder (no Qwen3 weights in sandbox). Action "
                 "labels are scenario intent; controller is a separate symbolic reference.",
        "aux_preservation_pct": round(100.0 * aux_preserved / len(test_s), 2),
        "systems": res,
        "latency": {
            "router_cpu_median_ms_batch1_this_machine": round(router_ms, 4),
            "fpga_rtl": fpga,
        },
    }
    with open(out_dir / "state_change_results.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)

    # Plot: per-variant action accuracy.
    names = ["A_no_update", "B_decisive", "C_conflict", "D_sensor_fault"]
    labels = ["A: no update\n(ASK)", "B: decisive\n(CONTINUE)", "C: conflict\n(REJECT)", "D: sensor fault\n(ISOLATE)"]
    fig, ax = plt.subplots(figsize=(10.5, 4.6), dpi=160)
    x = np.arange(4)
    w = 0.27
    series = [
        ("router_epi", "TERC router (h + epi)", "#1b9e77"),
        ("router_no_epi", "Router (h only, ablation)", "#d95f02"),
        ("router_epi_shuffled_at_test", "TERC router (epi shuffled)", "#7570b3"),
    ]
    for idx, (key, lab, color) in enumerate(series):
        vals = [res[key]["per_variant_pct"][n] for n in names]
        bars = ax.bar(x + (idx - 1) * w, vals, width=w, label=lab, color=color, edgecolor="black", linewidth=0.5)
        for b in bars:
            ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 1.2, f"{b.get_height():.0f}",
                    ha="center", va="bottom", fontsize=7.5)
    ax.axhline(25, color="red", linestyle="--", linewidth=1, label="chance / constant (25%)")
    ax.set_xticks(x); ax.set_xticklabels(labels, fontsize=8.5)
    ax.set_ylim(0, 112); ax.set_ylabel("Action accuracy (%)")
    ax.set_title("Same text, different external state: action accuracy per variant (n=300 pairs)")
    ax.grid(axis="y", alpha=0.35, linestyle="--"); ax.legend(fontsize=8, loc="lower left")
    plt.tight_layout()
    plt.savefig(out_dir / "state_change_results.png", bbox_inches="tight")
    plt.close(fig)
    print(f"[done] wrote {out_dir / 'state_change_results.json'} and .png")


if __name__ == "__main__":
    main()
