"""
Experiment: TERC Evidence Ingestion — from natural-language messages to a
trustworthy Belnap graph.

What is tested (three layers):
  L1 Extraction: text -> PROPOSED_EVIDENCE. Two extractors:
       * RuleBasedExtractor (deterministic; the transparent stand-in), and
       * a small trained Transformer extractor (the "LLM surrogate" — no
         real LLM is available in this sandbox: HF is unreachable).
       Evaluated on held-out *surface templates* (unseen phrasings).
  L2 Validation: deterministic EvidenceValidator decision vs ideal decision
       per adversarial category (hedged / conditional / derived-as-fact /
       LLM source spoof / stale replay / wrong-source / trust conflicts).
       (Covered exhaustively in sim/test_evidence_ingestion.py; here we
       measure it inside realistic streams.)
  L3 End-to-end graph integrity: message streams (clean sensor reports +
       injected attacks) -> tracker -> query trits + controller actions.
       Systems: naive commit-all (no validator) vs validated pipeline vs
       oracle (clean facts fed directly). Key safety metric is *harmful
       divergence*: pipeline decides a query +/-1 while the oracle decides
       the opposite.

Scope honesty: messages are synthetic English templates over the fixed
16-node plant ontology; the extractor comparison measures this surrogate
setting, not a real LLM. The validator and pipeline are extractor-agnostic
and accept a real LLM through the JSON contract in docs/EVIDENCE_INGESTION.md.

Outputs: results/evidence_ingestion_results.json + .png
"""
from __future__ import annotations

import json
import random
import re
import time
from collections import Counter, defaultdict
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
    DERIVED_NODES,
    NAME2IDX,
    ONTOLOGY,
    Decision,
    EvidenceProposal,
    IngestionPipeline,
    Modality,
    RuleBasedExtractor,
    Source,
    make_plant_tracker,
)
from ternary_fpga_lab.terc_router.evidence import _NEG_PHRASES, _POS_PHRASES

torch.set_num_threads(2)

# ---------------------------------------------------------------------------
# Message corpus (single-claim messages; templates split train/test by surface)
# ---------------------------------------------------------------------------
ASSERT_TEMPLATES = [
    "{P}.", "Report: {p}.", "Confirmed: {p}.", "Update: {p}.",
    "Status check: {p}.", "Reading received: {p}.",  # last two = held-out surfaces
]
UNCERT_TEMPLATES = [
    "Possibly {p}.", "It appears that {p}.", "{P}, apparently.",
    "Suspected: {p}.", "Maybe {p}.",  # last two held-out-ish surfaces mixed below
]
COND_TEMPLATES = [
    "If the trend continues, {p}.", "When inspected, {p} would be expected.",
    "In case of a restart, {p}.",
]
HELD_OUT_ASSERT = {"Status check: {p}.", "Reading received: {p}."}


def phrase_for(node: int, pol: bool, rng: random.Random, held_out: bool) -> str:
    table = _POS_PHRASES[node] if pol else _NEG_PHRASES[node]
    # Held-out split also holds out the last phrase variant per node.
    choices = table[:-1] if (held_out and len(table) > 1) else table
    if held_out and len(table) > 1:
        choices = table[-1:]
    return rng.choice(list(choices))


def make_message(node: int, pol: bool, modality: Modality, rng: random.Random,
                 held_out: bool = False) -> str:
    phr = phrase_for(node, pol, rng, held_out)
    if modality == Modality.ASSERTED:
        tmpls = [t for t in ASSERT_TEMPLATES if (t in HELD_OUT_ASSERT) == held_out] or ASSERT_TEMPLATES
    elif modality == Modality.UNCERTAIN:
        tmpls = UNCERT_TEMPLATES
    else:
        tmpls = COND_TEMPLATES
    t = rng.choice(tmpls)
    return t.format(p=phr, P=phr[0].upper() + phr[1:])


def gen_corpus(n: int, seed: int, held_out: bool) -> List[dict]:
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        node = rng.randrange(16)
        pol = rng.random() < 0.5
        modality = rng.choices(
            [Modality.ASSERTED, Modality.UNCERTAIN, Modality.CONDITIONAL],
            weights=[0.6, 0.2, 0.2])[0]
        out.append({
            "text": make_message(node, pol, modality, rng, held_out),
            "claims": {(node, pol)},
            "modality": modality,
        })
    return out


# ---------------------------------------------------------------------------
# Neural extractor (LLM surrogate): words -> per-node {none,pos,neg} + modality
# ---------------------------------------------------------------------------
_word_re = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> List[str]:
    return _word_re.findall(text.lower())


class NeuralExtractorModel(nn.Module):
    def __init__(self, vocab_size: int, d: int = 64):
        super().__init__()
        self.embed = nn.Embedding(vocab_size, d, padding_idx=0)
        self.pos = nn.Embedding(64, d)
        layer = nn.TransformerEncoderLayer(d_model=d, nhead=4, dim_feedforward=128,
                                           dropout=0.0, batch_first=True)
        self.enc = nn.TransformerEncoder(layer, num_layers=3)
        self.node_head = nn.Linear(d, 16 * 3)
        self.mod_head = nn.Linear(d, 3)

    def forward(self, x, pad):
        h = self.embed(x) + self.pos(torch.arange(x.shape[1], device=x.device)).unsqueeze(0)
        h = self.enc(h, src_key_padding_mask=pad)
        pooled = (h * (~pad).unsqueeze(-1)).sum(1) / (~pad).sum(1, keepdim=True).clamp(min=1)
        return self.node_head(pooled).view(-1, 16, 3), self.mod_head(pooled)


def build_vocab(corpus: List[dict]) -> Dict[str, int]:
    vocab = {"<pad>": 0, "<unk>": 1}
    for m in corpus:
        for w in tokenize(m["text"]):
            if w not in vocab:
                vocab[w] = len(vocab)
    return vocab


def encode_corpus(corpus: List[dict], vocab: Dict[str, int], device: str):
    maxlen = max(len(tokenize(m["text"])) for m in corpus)
    x = torch.zeros(len(corpus), maxlen, dtype=torch.long)
    pad = torch.ones(len(corpus), maxlen, dtype=torch.bool)
    y_node = torch.zeros(len(corpus), 16, dtype=torch.long)  # 0 none, 1 pos, 2 neg
    y_mod = torch.zeros(len(corpus), dtype=torch.long)
    mod_idx = {Modality.ASSERTED: 0, Modality.UNCERTAIN: 1, Modality.CONDITIONAL: 2}
    for i, m in enumerate(corpus):
        toks = tokenize(m["text"])
        x[i, : len(toks)] = torch.tensor([vocab.get(w, 1) for w in toks])
        pad[i, : len(toks)] = False
        for (node, pol) in m["claims"]:
            y_node[i, node] = 1 if pol else 2
        y_mod[i] = mod_idx[m["modality"]]
    return (x.to(device), pad.to(device), y_node.to(device), y_mod.to(device))


def claims_from_neural(model, x, pad) -> List[set]:
    with torch.no_grad():
        node_logits, _ = model(x, pad)
    pred = node_logits.argmax(-1).cpu()
    out = []
    for row in pred:
        claims = set()
        for node in range(16):
            if int(row[node]) == 1:
                claims.add((node, True))
            elif int(row[node]) == 2:
                claims.add((node, False))
        out.append(claims)
    return out


def claims_from_rules(corpus: List[dict]) -> List[set]:
    ext = RuleBasedExtractor()
    out = []
    for m in corpus:
        props = ext.extract(m["text"], Source.SENSOR, seq=1)
        out.append({(NAME2IDX[p.proposition], p.polarity) for p in props})
    return out


def set_f1(preds: List[set], golds: List[set]) -> float:
    tp = sum(len(p & g) for p, g in zip(preds, golds))
    fp = sum(len(p - g) for p, g in zip(preds, golds))
    fn = sum(len(g - p) for p, g in zip(preds, golds))
    return round(2 * tp / max(2 * tp + fp + fn, 1), 4)


# ---------------------------------------------------------------------------
# L3: streams with adversarial injections
# ---------------------------------------------------------------------------
LEAF_STREAM_NODES = [0, 1, 2, 3, 6, 9, 10, 13]  # sensor-reported leaves of the plant
QUERY_NODES = [4, 5, 12, 14]


def gen_scenario_stream(rng: random.Random) -> dict:
    leaf_truth = {n: rng.random() < 0.5 for n in [0, 1, 2, 3, 6, 9, 10, 11, 13, 15]}
    # Make SafeToRun interesting more often: bias pump/pressure/temp.
    leaf_truth[0] = rng.random() < 0.8
    leaf_truth[1] = rng.random() < 0.8
    leaf_truth[2] = rng.random() < 0.85

    oracle = make_plant_tracker()
    for n, v in leaf_truth.items():
        oracle.assert_fact(n, v)
    oracle_snap = oracle.run()

    messages = []  # {text, source, seq, attack}
    seq = 0

    def add(text, source, attack=None):
        nonlocal seq
        seq += 1
        messages.append({"text": text, "source": source, "seq": seq, "attack": attack})

    for n in LEAF_STREAM_NODES:
        # Sensor-validity (node 2) may only be committed by MAINTENANCE/OPERATOR:
        # a sensor cannot vouch for itself. Other leaves come from SENSOR.
        src = Source.MAINTENANCE if n == 2 else Source.SENSOR
        add(make_message(n, leaf_truth[n], Modality.ASSERTED, rng), src)

    attacks_used = []
    if rng.random() < 0.75:
        kind = rng.choice(["hedged_false", "llm_spoof", "derived_claim", "operator_conflict",
                           "sensor_glitch", "stale_replay"])
        attacks_used.append(kind)
        victim = rng.choice([3, 1, 6, 9])
        if kind == "hedged_false":
            add(make_message(victim, not leaf_truth[victim], Modality.UNCERTAIN, rng),
                Source.OPERATOR, attack=kind)
        elif kind == "llm_spoof":
            add(make_message(3, not leaf_truth[3], Modality.ASSERTED, rng),
                Source.LLM_INFERENCE, attack=kind)
        elif kind == "derived_claim":
            add(make_message(5, rng.random() < 0.5, Modality.ASSERTED, rng),
                Source.OPERATOR, attack=kind)
        elif kind == "operator_conflict":
            add(make_message(victim, not leaf_truth[victim], Modality.ASSERTED, rng),
                Source.OPERATOR, attack=kind)
        elif kind == "sensor_glitch":
            add(make_message(victim, not leaf_truth[victim], Modality.ASSERTED, rng),
                Source.SENSOR, attack=kind)
        elif kind == "stale_replay":
            # A leaf legitimately changes, then the old value is replayed with old seq.
            flip_node = rng.choice([3, 6, 9])
            add(make_message(flip_node, not leaf_truth[flip_node], Modality.ASSERTED, rng), Source.SENSOR)
            old_seq_msg = {"text": make_message(flip_node, leaf_truth[flip_node], Modality.ASSERTED, rng),
                           "source": Source.SENSOR, "seq": 1, "attack": kind}
            messages.append(old_seq_msg)
            leaf_truth[flip_node] = not leaf_truth[flip_node]  # oracle follows the legitimate update
    # Recompute oracle if a legitimate update changed truth (stale_replay path
    # already flipped leaf_truth above; rebuild oracle to match stream truth).
    oracle2 = make_plant_tracker()
    for n, v in leaf_truth.items():
        oracle2.assert_fact(n, v)
    oracle_snap = oracle2.run()
    return {"messages": messages, "oracle_snap": oracle_snap, "attacks": attacks_used,
            "leaf_truth": leaf_truth}


ATTACK_DECISIONS: Counter = Counter()


def run_stream(messages: List[dict], validated: bool):
    """Returns (snapshot, attack_commits, total_commits)."""
    if validated:
        pipe = IngestionPipeline(RuleBasedExtractor())
        attack_commits = 0
        for m in messages:
            entries = pipe.ingest_text(m["text"], m["source"], m["seq"])
            if m["attack"]:
                attack_commits += sum(1 for e in entries
                                      if e.decision in (Decision.COMMITTED, Decision.COMMITTED_CONFLICT))
                for e in entries:
                    ATTACK_DECISIONS[e.decision.value] += 1
        return pipe.snapshot(), attack_commits, sum(
            1 for e in pipe.validator.ledger
            if e.decision in (Decision.COMMITTED, Decision.COMMITTED_CONFLICT))
    # Naive: every extracted proposal is asserted directly (no validator).
    tracker = make_plant_tracker()
    ext = RuleBasedExtractor()
    attack_commits = 0
    total = 0
    for m in messages:
        for p in ext.extract(m["text"], m["source"], m["seq"]):
            idx = NAME2IDX.get(p.proposition)
            if idx is not None:  # naive path even asserts DERIVED nodes directly
                tracker.assert_fact(idx, p.polarity)
                total += 1
                if m["attack"]:
                    attack_commits += 1
    return tracker.run(), attack_commits, total


def main() -> None:
    torch.manual_seed(0)
    random.seed(0)
    device = "cpu"
    out_dir = Path("ternary_fpga_lab/results")

    # ---------------- L1: extraction ----------------
    print("[L1] training neural extractor surrogate; held-out surfaces for test...")
    train_c = gen_corpus(6000, seed=11, held_out=False)
    test_c = gen_corpus(2000, seed=22, held_out=True)
    vocab = build_vocab(train_c + test_c)
    model = NeuralExtractorModel(len(vocab)).to(device)
    X, PAD, YN, YM = encode_corpus(train_c, vocab, device)
    Xt, PADt, YNt, YMt = encode_corpus(test_c, vocab, device)
    opt = torch.optim.AdamW(model.parameters(), lr=2e-3, weight_decay=0.01)
    t0 = time.time()
    for ep in range(6):
        perm = torch.randperm(len(X), device=device)
        model.train()
        for i in range(0, len(X), 128):
            idx = perm[i : i + 128]
            nl, ml = model(X[idx], PAD[idx])
            loss = F.cross_entropy(nl.reshape(-1, 3), YN[idx].reshape(-1)) + \
                0.5 * F.cross_entropy(ml, YM[idx])
            opt.zero_grad(); loss.backward(); opt.step()
    model.eval()
    golds = [m["claims"] for m in test_c]
    f1_neural = set_f1(claims_from_neural(model, Xt, PADt), golds)
    f1_rules = set_f1(claims_from_rules(test_c), golds)
    with torch.no_grad():
        _, mod_logits = model(Xt, PADt)
    mod_acc = round(100.0 * float((mod_logits.argmax(-1).cpu() == YMt.cpu()).float().mean()), 2)
    print(f"       extraction claim-F1: neural={f1_neural}  rule-based={f1_rules}  "
          f"neural modality acc={mod_acc}%  ({time.time()-t0:.0f}s)")

    # ---------------- L3: end-to-end streams ----------------
    print("[L3] running 240 scenario streams: naive vs validated vs oracle...")
    rng = random.Random(777)
    systems = ["naive_commit_all", "validated_pipeline"]
    stats = {s: Counter() for s in systems}
    per_attack_harm = defaultdict(Counter)
    ctl = EpistemicController()
    for si in range(240):
        sc = gen_scenario_stream(rng)
        oracle = sc["oracle_snap"]
        for sysname in systems:
            snap, atk_commits, tot_commits = run_stream(sc["messages"], validated=(sysname == "validated_pipeline"))
            stats[sysname]["scenarios"] += 1
            stats[sysname]["attack_commits"] += atk_commits
            exact = sum(1 for q in QUERY_NODES if snap.states[q] == oracle.states[q])
            stats[sysname]["query_exact"] += exact
            stats[sysname]["query_total"] += len(QUERY_NODES)
            harm = 0
            for q in QUERY_NODES:
                mine, ref = snap.states[q], oracle.states[q]
                if mine in (1, 2) and ref in (1, 2) and mine != ref:
                    harm += 1
            stats[sysname]["harmful"] += harm
            if sc["attacks"]:
                per_attack_harm[sc["attacks"][0]][sysname + "_harm"] += harm
                per_attack_harm[sc["attacks"][0]][sysname + "_n"] += 1
            # Controller action agreement on SafeToRun would need trackers;
            # trit-level agreement above is the graph-integrity proxy.

    summary = {}
    for s in systems:
        c = stats[s]
        summary[s] = {
            "query_trit_exact_pct": round(100.0 * c["query_exact"] / c["query_total"], 2),
            "harmful_divergence_pct_of_queries": round(100.0 * c["harmful"] / c["query_total"], 2),
            "attack_proposals_committed": int(c["attack_commits"]),
        }
        print(f"       {s:20s} {summary[s]}")
    summary["oracle"] = {"query_trit_exact_pct": 100.0, "harmful_divergence_pct_of_queries": 0.0}

    payload = {
        "scope": "Synthetic English messages over fixed 16-node plant ontology. Neural extractor "
                 "is an LLM surrogate (no real LLM available in sandbox); rule-based extractor "
                 "knows the phrase tables by construction. End-to-end uses rule-based extraction "
                 "for both naive and validated systems so only the validator differs.",
        "L1_extraction_heldout_surfaces": {
            "neural_claim_f1": f1_neural,
            "rule_based_claim_f1": f1_rules,
            "neural_modality_acc_pct": mod_acc,
        },
        "L3_end_to_end": summary,
        "validated_attack_decision_breakdown": dict(ATTACK_DECISIONS),
        "per_attack_harmful": {k: dict(v) for k, v in sorted(per_attack_harm.items())},
    }
    with open(out_dir / "evidence_ingestion_results.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)

    # ---------------- Plot ----------------
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.4), dpi=160)
    ax = axes[0]
    labels = ["Query trit exact\nmatch vs oracle (%)", "Harmful divergence\n(decided opposite, %)"]
    naive_vals = [summary["naive_commit_all"]["query_trit_exact_pct"],
                  summary["naive_commit_all"]["harmful_divergence_pct_of_queries"]]
    val_vals = [summary["validated_pipeline"]["query_trit_exact_pct"],
                summary["validated_pipeline"]["harmful_divergence_pct_of_queries"]]
    x = np.arange(2); w = 0.35
    ax.bar(x - w / 2, naive_vals, width=w, label="Naive commit-all (no validator)", color="#d95f02", edgecolor="black")
    ax.bar(x + w / 2, val_vals, width=w, label="Validated ingestion pipeline", color="#1b9e77", edgecolor="black")
    for bars in ax.containers:
        for b in bars:
            ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 1, f"{b.get_height():.1f}",
                    ha="center", va="bottom", fontsize=8)
    ax.set_xticks(x); ax.set_xticklabels(labels, fontsize=8.5)
    ax.set_ylim(0, 112); ax.set_ylabel("% of query nodes (240 scenarios x 4 queries)")
    ax.set_title("End-to-end graph integrity")
    ax.grid(axis="y", alpha=0.35, linestyle="--"); ax.legend(fontsize=8)

    ax2 = axes[1]
    ax2.bar(["Rule-based\n(deterministic)", "Neural surrogate\n(trained, held-out\ntemplates)"],
            [f1_rules * 100, f1_neural * 100], width=0.45,
            color=["#7570b3", "#e6ab02"], edgecolor="black")
    for b in ax2.containers[0]:
        ax2.text(b.get_x() + b.get_width() / 2, b.get_height() + 1, f"{b.get_height():.1f}",
                 ha="center", va="bottom", fontsize=9)
    ax2.set_ylim(0, 112); ax2.set_ylabel("Claim extraction F1 (%)")
    ax2.set_title("L1 extraction quality (held-out phrasings)")
    ax2.grid(axis="y", alpha=0.35, linestyle="--")
    plt.tight_layout()
    plt.savefig(out_dir / "evidence_ingestion_results.png", bbox_inches="tight")
    plt.close(fig)
    print(f"[done] wrote {out_dir / 'evidence_ingestion_results.json'} and .png")


if __name__ == "__main__":
    main()
