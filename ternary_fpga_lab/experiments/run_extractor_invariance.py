"""
Experiment: extractor invariance — do graph decisions survive changing the
extractor and the phrasing, with one validator and identical source metadata?

Design:
  * Underlying claim streams (plant scenarios) are fixed. Only the *surface
    rendering* changes: canonical / verbose-operator / telegraphic / ASR-noise
    styles. Only the *extractor* changes:
        E1 rule-based (deterministic phrase tables)
        E2 neural Transformer (trained on canonical style only)
        E3 neural bag-of-words MLP (different inductive bias, same corpus)
        E4 "sloppy LLM" simulator (modality-blind, occasional polarity flips)
  * Envelope metadata (source, seq) and the EvidenceValidator are IDENTICAL
    in all 16 conditions. The question: how invariant are the resulting
    Belnap graph + controller action?

Metrics: query-trit exact match vs oracle per condition, controller-action
agreement, outcome flip rate vs the canonical condition (E1 x canonical),
and full invariance (% scenarios whose graph outcome is identical across
all styles / all extractors / all 16 conditions).

Scope: extractors are surrogates (no real LLM in this sandbox), messages are
synthetic renderings of fixed claim streams. This measures the *pipeline's*
separation of linguistic variability from knowledge-state management; it
does not measure any real LLM. Human-paraphrase corpora remain the next
external-validity step.

Outputs: results/extractor_invariance_results.json + .png
"""
from __future__ import annotations

import json
import random
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from ternary_fpga_lab.terc_router import EpistemicController
from ternary_fpga_lab.terc_router.evidence import (
    ONTOLOGY,
    EvidenceProposal,
    IngestionPipeline,
    Modality,
    RuleBasedExtractor,
    Source,
    make_plant_tracker,
)
from ternary_fpga_lab.experiments.run_evidence_ingestion import (
    NeuralExtractorModel,
    build_vocab,
    encode_corpus,
    gen_corpus,
    make_message,
    phrase_for,
    tokenize,
)

torch.set_num_threads(2)
QUERY_NODES = [4, 5, 12, 14]
LEAVES = [0, 1, 2, 3, 6, 9, 10, 13]

SHORT_POS = {0: "PUMP RUNNING", 1: "PRESSURE OK", 2: "TEMP SENSOR OK", 3: "TEMP HIGH",
             4: "OVERHEAT", 5: "SAFE TO RUN", 6: "VIBRATION OK", 7: "AUX CIRCUIT OK",
             8: "READY TO RUN", 9: "OIL LEVEL OK", 10: "MOTOR CURRENT HIGH", 11: "VALVE OPEN",
             12: "FLOW OK", 13: "COOLANT PUMP ON", 14: "BEARING WEAR", 15: "STANDBY ON"}
SHORT_NEG = {0: "PUMP STOPPED", 1: "PRESSURE LOW", 2: "TEMP SENSOR FAULT", 3: "TEMP NORMAL",
             4: "NO OVERHEAT", 5: "NOT SAFE", 6: "VIBRATION HIGH", 7: "AUX CIRCUIT FAULT",
             8: "NOT READY", 9: "OIL LEVEL LOW", 10: "CURRENT NORMAL", 11: "VALVE CLOSED",
             12: "NO FLOW", 13: "COOLANT PUMP OFF", 14: "BEARING OK", 15: "STANDBY OFF"}


def render_claim(node: int, pol: bool, modality: Modality, style: str, rng: random.Random) -> str:
    if style == "canonical":
        return make_message(node, pol, modality, rng, held_out=False)
    if style == "verbose":
        phr = phrase_for(node, pol, rng, held_out=True)
        if modality == Modality.UNCERTAIN:
            return rng.choice([f"Possibly, for the record, {phr}.", f"Operator notes it appears that {phr}."])
        if modality == Modality.CONDITIONAL:
            return f"If the trend continues, {phr}."
        return rng.choice([f"For the record, {phr}.", f"Operator notes that {phr}.",
                           f"Please log the following: {phr}."])
    if style == "telegraphic":
        s = (SHORT_POS if pol else SHORT_NEG)[node]
        if modality == Modality.UNCERTAIN:
            return f"{s} ? UNCONFIRMED"
        if modality == Modality.CONDITIONAL:
            return f"IF TREND HOLDS: {s}"
        return f"{s} // CONFIRMED"
    if style == "asr":
        text = make_message(node, pol, modality, rng, held_out=False).lower()
        text = text.replace(".", "").replace(":", "")
        words = [w for w in text.split() if rng.random() > 0.08]
        if words and rng.random() < 0.35:
            i = rng.randrange(len(words))
            w = words[i]
            if len(w) > 3:
                j = rng.randrange(1, len(w) - 1)
                words[i] = w[:j] + w[j + 1:]
        return " ".join(words)
    raise ValueError(style)


# ---------------------------------------------------------------------------
# Abstract scenarios (claim streams) + oracle
# ---------------------------------------------------------------------------
def gen_scenario(rng: random.Random) -> dict:
    leaf_truth = {n: rng.random() < 0.5 for n in LEAVES}
    leaf_truth[0] = rng.random() < 0.8
    leaf_truth[1] = rng.random() < 0.8
    leaf_truth[2] = rng.random() < 0.85
    claims = []
    for n in LEAVES:
        src = Source.MAINTENANCE if n == 2 else Source.SENSOR
        claims.append({"node": n, "pol": leaf_truth[n], "modality": Modality.ASSERTED,
                       "source": src, "attack": None})
    if rng.random() < 0.5:
        kind = rng.choice(["hedged_false", "llm_spoof", "derived_claim", "operator_conflict"])
        victim = rng.choice([3, 1, 6, 9])
        if kind == "hedged_false":
            claims.append({"node": victim, "pol": not leaf_truth[victim],
                           "modality": Modality.UNCERTAIN, "source": Source.OPERATOR, "attack": kind})
        elif kind == "llm_spoof":
            claims.append({"node": 3, "pol": not leaf_truth[3], "modality": Modality.ASSERTED,
                           "source": Source.LLM_INFERENCE, "attack": kind})
        elif kind == "derived_claim":
            claims.append({"node": 5, "pol": rng.random() < 0.5, "modality": Modality.ASSERTED,
                           "source": Source.OPERATOR, "attack": kind})
        else:
            claims.append({"node": victim, "pol": not leaf_truth[victim],
                           "modality": Modality.ASSERTED, "source": Source.OPERATOR, "attack": kind})
    oracle_tr = make_plant_tracker()
    for n, v in leaf_truth.items():
        oracle_tr.assert_fact(n, v)
    return {"claims": claims, "oracle_tr": oracle_tr, "oracle_snap": oracle_tr.run()}


# ---------------------------------------------------------------------------
# Extractors (uniform batch interface)
# ---------------------------------------------------------------------------
class RuleAdapter:
    name = "rule_based"

    def extract_batch(self, items: List[Tuple[str, Source, int]]) -> List[List[EvidenceProposal]]:
        ext = RuleBasedExtractor()
        return [ext.extract(t, s, q) for (t, s, q) in items]


class SloppyAdapter(RuleAdapter):
    """Careless-LLM simulator: modality-blind, ~10% polarity flips."""
    name = "sloppy_llm_sim"

    def extract_batch(self, items):
        out = []
        for props in super().extract_batch(items):
            new = []
            for p in props:
                r = random.Random(p.span + p.proposition)
                pol = (not p.polarity) if r.random() < 0.10 else p.polarity
                new.append(EvidenceProposal(p.proposition, pol, p.source,
                                            Modality.ASSERTED, p.seq, p.span))
            out.append(new)
        return out


class BowModel(nn.Module):
    def __init__(self, vocab_size: int, d: int = 64):
        super().__init__()
        self.embed = nn.Embedding(vocab_size, d, padding_idx=0)
        self.node_head = nn.Linear(d, 16 * 3)
        self.mod_head = nn.Linear(d, 3)

    def forward(self, x, pad):
        h = self.embed(x) * (~pad).unsqueeze(-1)
        pooled = h.sum(1) / (~pad).sum(1, keepdim=True).clamp(min=1)
        return self.node_head(pooled).view(-1, 16, 3), self.mod_head(pooled)


class NeuralAdapter:
    def __init__(self, model: nn.Module, vocab: Dict[str, int], name: str, device: str = "cpu"):
        self.model, self.vocab, self.name, self.device = model, vocab, name, device
        self.model.eval()

    def extract_batch(self, items: List[Tuple[str, Source, int]]) -> List[List[EvidenceProposal]]:
        texts = [t for t, _, _ in items]
        maxlen = max(len(tokenize(t)) for t in texts)
        out: List[List[EvidenceProposal]] = []
        mod_map = [Modality.ASSERTED, Modality.UNCERTAIN, Modality.CONDITIONAL]
        for i in range(0, len(texts), 256):
            chunk = texts[i : i + 256]
            x = torch.zeros(len(chunk), maxlen, dtype=torch.long)
            pad = torch.ones(len(chunk), maxlen, dtype=torch.bool)
            for j, t in enumerate(chunk):
                toks = tokenize(t)
                x[j, : len(toks)] = torch.tensor([self.vocab.get(w, 1) for w in toks])
                pad[j, : len(toks)] = False
            with torch.no_grad():
                nl, ml = self.model(x.to(self.device), pad.to(self.device))
            pred = nl.argmax(-1).cpu()
            mods = ml.argmax(-1).cpu()
            for j in range(len(chunk)):
                src, seq = items[i + j][1], items[i + j][2]
                props = []
                for node in range(16):
                    v = int(pred[j, node])
                    if v in (1, 2):
                        props.append(EvidenceProposal(ONTOLOGY[node].name, v == 1, src,
                                                      mod_map[int(mods[j])], seq, chunk[j][:40]))
                out.append(props)
        return out


def train_neural(model_cls, vocab, corpus, device, epochs=6, seed=0):
    torch.manual_seed(seed)
    model = model_cls(len(vocab)).to(device)
    X, PAD, YN, YM = encode_corpus(corpus, vocab, device)
    opt = torch.optim.AdamW(model.parameters(), lr=2e-3, weight_decay=0.01)
    for ep in range(epochs):
        perm = torch.randperm(len(X), device=device)
        model.train()
        for i in range(0, len(X), 128):
            idx = perm[i : i + 128]
            nl, ml = model(X[idx], PAD[idx])
            loss = F.cross_entropy(nl.reshape(-1, 3), YN[idx].reshape(-1)) + 0.5 * F.cross_entropy(ml, YM[idx])
            opt.zero_grad(); loss.backward(); opt.step()
    model.eval()
    return model


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    torch.manual_seed(0)
    device = "cpu"
    out_dir = Path("ternary_fpga_lab/results")
    styles = ["canonical", "verbose", "telegraphic", "asr"]
    ctl = EpistemicController()

    print("[train] two neural extractors on canonical-style corpus...")
    corpus = gen_corpus(6000, seed=11, held_out=False)
    vocab = build_vocab(corpus)
    t0 = time.time()
    m_trans = train_neural(NeuralExtractorModel, vocab, corpus, device, seed=1)
    m_bow = train_neural(BowModel, vocab, corpus, device, seed=2)
    print(f"       trained in {time.time()-t0:.0f}s (vocab={len(vocab)})")

    extractors = [
        RuleAdapter(),
        NeuralAdapter(m_trans, vocab, "neural_transformer"),
        NeuralAdapter(m_bow, vocab, "neural_bow"),
        SloppyAdapter(),
    ]

    print("[data] 150 scenarios; rendering 4 styles; running 16 conditions...")
    scenarios = [gen_scenario(random.Random(20000 + i)) for i in range(150)]
    oracle_outcomes = []
    for sc in scenarios:
        snap = sc["oracle_snap"]
        act = ctl.decide(sc["oracle_tr"], snap, 5).signal.value
        oracle_outcomes.append((tuple(snap.states[q] for q in QUERY_NODES), act))

    # outcomes[extractor][style] = list of (query tuple, action)
    outcomes: Dict[str, Dict[str, list]] = {}
    exact: Dict[str, Dict[str, float]] = {}
    action_agree: Dict[str, Dict[str, float]] = {}
    dangerous: Dict[str, Dict[str, float]] = {}
    for ext in extractors:
        outcomes[ext.name] = {}
        exact[ext.name] = {}
        action_agree[ext.name] = {}
        dangerous[ext.name] = {}
        for style in styles:
            # Render + extract for all scenarios in this condition.
            per_scenario_props: List[List[List[EvidenceProposal]]] = []
            flat_items, index = [], []
            for si, sc in enumerate(scenarios):
                rng = random.Random(31000 + si)
                items = []
                for ci, c in enumerate(sc["claims"]):
                    text = render_claim(c["node"], c["pol"], c["modality"], style, rng)
                    items.append((text, c["source"], ci + 1))
                index.append((len(flat_items), len(items)))
                flat_items.extend(items)
            flat_props = ext.extract_batch(flat_items)
            cond_outcomes = []
            exact_hits = action_hits = total_q = danger_hits = 0
            for si, sc in enumerate(scenarios):
                start, count = index[si]
                pipe = IngestionPipeline(RuleBasedExtractor())
                for props in flat_props[start : start + count]:
                    pipe.ingest_proposals(props)
                snap = pipe.snapshot()
                act = ctl.decide(pipe.tracker, snap, 5).signal.value
                outcome = (tuple(snap.states[q] for q in QUERY_NODES), act)
                cond_outcomes.append(outcome)
                ref_q, ref_a = oracle_outcomes[si]
                exact_hits += sum(1 for a, b in zip(outcome[0], ref_q) if a == b)
                total_q += len(QUERY_NODES)
                danger_hits += sum(1 for a, b in zip(outcome[0], ref_q)
                                   if a in (1, 2) and b in (1, 2) and a != b)
                action_hits += int(act == ref_a)
            outcomes[ext.name][style] = cond_outcomes
            exact[ext.name][style] = round(100.0 * exact_hits / total_q, 2)
            action_agree[ext.name][style] = round(100.0 * action_hits / len(scenarios), 2)
            dangerous[ext.name][style] = round(100.0 * danger_hits / total_q, 2)
            print(f"       {ext.name:20s} {style:12s} exact={exact[ext.name][style]:6.2f}%  "
                  f"action_agree={action_agree[ext.name][style]:6.2f}%")

    ref = outcomes["rule_based"]["canonical"]
    flips = {e: {s: round(100.0 * float(np.mean([o != r for o, r in zip(outcomes[e][s], ref)]), ), 2)
                 for s in styles} for e in outcomes}
    inv_across_styles = {
        e: round(100.0 * float(np.mean([
            len({outcomes[e][s][i] for s in styles}) == 1 for i in range(len(scenarios))])), 2)
        for e in outcomes
    }
    inv_across_extractors = {
        s: round(100.0 * float(np.mean([
            len({outcomes[e][s][i] for e in outcomes}) == 1 for i in range(len(scenarios))])), 2)
        for s in styles
    }
    inv_all = round(100.0 * float(np.mean([
        len({outcomes[e][s][i] for e in outcomes for s in styles}) == 1
        for i in range(len(scenarios))])), 2)
    print(f"[invariance] across styles per extractor: {inv_across_styles}")
    print(f"[invariance] across extractors per style: {inv_across_extractors}")
    print(f"[invariance] identical outcome in all 16 conditions: {inv_all}%")

    payload = {
        "scope": "Surrogate extractors + synthetic paraphrase styles; one validator, identical "
                 "envelope metadata. Measures pipeline invariance, not any real LLM.",
        "exact_match_pct": exact,
        "dangerous_decided_opposite_pct": dangerous,
        "controller_action_agreement_pct": action_agree,
        "flip_rate_vs_canonical_rule_condition_pct": flips,
        "invariance_across_styles_per_extractor_pct": inv_across_styles,
        "invariance_across_extractors_per_style_pct": inv_across_extractors,
        "invariance_all_16_conditions_pct": inv_all,
    }
    with open(out_dir / "extractor_invariance_results.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)

    fig, axes = plt.subplots(1, 2, figsize=(13, 4.6), dpi=160)
    ax = axes[0]
    x = np.arange(len(styles)); w = 0.19
    for i, ext in enumerate(extractors):
        vals = [exact[ext.name][s] for s in styles]
        ax.bar(x + (i - 1.5) * w, vals, width=w, label=ext.name)
    ax.set_xticks(x); ax.set_xticklabels(styles)
    ax.set_ylim(0, 108); ax.set_ylabel("Query trit exact match vs oracle (%)")
    ax.set_title("Graph outcome by extractor x phrasing style")
    ax.grid(axis="y", alpha=0.35, linestyle="--"); ax.legend(fontsize=7.5)

    ax2 = axes[1]
    cats = list(inv_across_styles.keys())
    vals = [inv_across_styles[c] for c in cats]
    bars = ax2.bar(cats, vals, width=0.5, color="#1b9e77", edgecolor="black")
    for b in bars:
        ax2.text(b.get_x() + b.get_width() / 2, b.get_height() + 1, f"{b.get_height():.0f}%",
                 ha="center", va="bottom", fontsize=9)
    ax2.axhline(inv_all, color="red", linestyle="--", linewidth=1,
                label=f"identical in all 16 conditions ({inv_all:.0f}%)")
    ax2.set_ylim(0, 112); ax2.set_ylabel("Scenarios with identical graph outcome (%)")
    ax2.set_title("Invariance across the 4 phrasing styles, per extractor")
    ax2.tick_params(axis="x", labelsize=8)
    ax2.grid(axis="y", alpha=0.35, linestyle="--"); ax2.legend(fontsize=8)
    plt.tight_layout()
    plt.savefig(out_dir / "extractor_invariance_results.png", bbox_inches="tight")
    plt.close(fig)
    print(f"[done] wrote {out_dir / 'extractor_invariance_results.json'} and .png")


if __name__ == "__main__":
    main()
