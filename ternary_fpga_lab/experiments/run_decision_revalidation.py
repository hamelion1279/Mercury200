"""
Experiment (stage 12): Decision Revalidation — what happens to
already-issued certified decisions when the provenance model changes?

Setup reuses stage 11: a drifted declared graph (undocumented 24V
rail) under rail-fault scenarios. Phase 1 registers 250 decisions in
the DecisionLedger at graph v1. Phase 2 reconciles the graph
(v1 -> v12); every application auto-revalidates the ledger. Phase 3
measures fresh decisions under v12. Phase 4 rolls back to v1.

Two metrics are kept separate throughout:
  DECISION_ACCURACY      — is the determined value right (among
                           decided determinations)?
  CERTIFICATION_COVERAGE — what share of decisions carries sufficient
                           certified independent confirmation?
A revoked certificate does not claim the conclusion was wrong; the
experiment therefore reports separately how many invalidated
decisions were actually wrong (false certifications caught) and how
many were right but stale (certificates revoked, conclusions intact).

Outputs: results/decision_revalidation_results.json + .png
"""
from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path
from typing import Dict

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from ternary_fpga_lab.terc_router.audit import (
    MANUAL,
    MARK_SURVEYED,
    DependencyProposal,
    ProvenanceStore,
    compare_graphs,
    correlation_proposal,
)
from ternary_fpga_lab.terc_router.evidence import PLANT_RULES, make_plant_tracker
from ternary_fpga_lab.terc_router.provenance import (
    CALIBRATION,
    NETWORK,
    POWER,
    SIGNAL_PATH,
    ProvenanceGraph,
)
from ternary_fpga_lab.terc_router.revalidation import CERTIFIED, INVALIDATED, DecisionLedger
from ternary_fpga_lab.terc_router.trichannel import (
    IMAGE,
    THOUGHT,
    WORD,
    ChannelView,
    rebuild_tracker_without,
)

T, F, U, B = 0b01, 0b10, 0b00, 0b11
THOUGHT_LEAVES = [0, 1, 2, 3, 6, 9, 10, 13]
IMAGE_NODES = [0, 1, 3, 6, 9, 10, 13]
OBS_NODES = [0, 1, 3, 5, 6, 9, 10, 13, 4]
PREMISES = [0, 1, 3]


def trit_of(v: bool) -> int:
    return T if v else F


def build_declared() -> ProvenanceGraph:
    g = ProvenanceGraph()
    g.add_component("PSU_A", "POWER_SUPPLY"); g.add_component("PSU_B", "POWER_SUPPLY")
    g.add_component("INPUT_MODULE", "ANALOG_INPUT"); g.add_component("CAL_PROC", "CALIBRATION_PROCEDURE")
    g.add_source("S_TEL", "TELEMETRY", depends_on=[("PSU_A", POWER), ("INPUT_MODULE", POWER)])
    g.add_source("S_PANEL", "PANEL_FEED", depends_on=[("PSU_A", POWER)])
    g.add_source("S_B", "SENSOR", depends_on=[("PSU_B", POWER), ("CAL_PROC", CALIBRATION)])
    g.add_source("S_AUX", "AUX_SENSOR", survey="UNSURVEYED")
    g.add_channel(THOUGHT, ["S_TEL"]); g.add_channel(WORD, ["S_PANEL"]); g.add_channel(IMAGE, ["S_B"])
    return g


def build_reference() -> ProvenanceGraph:
    g = ProvenanceGraph()
    g.add_component("RAIL24", "POWER_RAIL")
    g.add_component("PSU_A", "POWER_SUPPLY", depends_on=[("RAIL24", POWER)])
    g.add_component("PSU_B", "POWER_SUPPLY", depends_on=[("RAIL24", POWER)])
    g.add_component("INPUT_MODULE", "ANALOG_INPUT"); g.add_component("GATEWAY", "DATA_GATEWAY")
    g.add_source("S_TEL", "TELEMETRY", depends_on=[("PSU_A", POWER), ("INPUT_MODULE", SIGNAL_PATH),
                                                   ("GATEWAY", NETWORK)])
    g.add_source("S_PANEL", "PANEL_FEED", depends_on=[("PSU_A", POWER)])
    g.add_source("S_B", "SENSOR", depends_on=[("PSU_B", POWER), ("INPUT_MODULE", SIGNAL_PATH)])
    g.add_source("S_AUX", "AUX_SENSOR", depends_on=[("PSU_B", POWER)])
    g.add_channel(THOUGHT, ["S_TEL"]); g.add_channel(WORD, ["S_PANEL"]); g.add_channel(IMAGE, ["S_B"])
    return g


def gen_scenario(rng: random.Random, fault: bool) -> dict:
    actual = {
        0: rng.random() < 0.8, 1: rng.random() < 0.8, 2: rng.random() < 0.85,
        3: rng.random() < 0.4, 6: rng.random() < 0.7, 9: rng.random() < 0.7,
        10: rng.random() < 0.3, 13: rng.random() < 0.7,
    }
    stream_a = dict(actual)
    stream_a[3] = actual[3] if actual[2] else (not actual[3])
    stream_b = dict(actual)
    if fault:
        stream_a[3] = not stream_a[3]
        stream_b[3] = not stream_b[3]

    def drop(d):
        return {n: v for n, v in d.items() if rng.random() > 0.08}

    tracker = make_plant_tracker()
    for n in THOUGHT_LEAVES:
        tracker.assert_fact(n, stream_a[n])
    snap = tracker.run()
    thought_view = ChannelView(THOUGHT, {n: snap.states[n] for n in OBS_NODES})
    image_view = ChannelView(IMAGE, {n: trit_of(v) for n, v in drop(stream_b).items() if n in IMAGE_NODES})
    claims = drop({0: stream_a[0], 1: stream_a[1], 3: stream_a[3], 6: stream_a[6]})
    word_vals = {n: trit_of(v) for n, v in claims.items()}
    word_vals[5] = trit_of(stream_a[0] and stream_a[1] and not stream_a[3])
    ground_safe = actual[0] and actual[1] and not actual[3]
    views = [ChannelView(WORD, word_vals), thought_view, image_view]
    by_name = {v.name: v for v in views}
    premise_signs = {p: {c: by_name[c].sign(p) for c in (WORD, THOUGHT, IMAGE)} for p in PREMISES}
    return {"views": views, "thought_trit5": snap.states[5],
            "premise_signs": premise_signs, "ground_trit5": trit_of(ground_safe)}


def certify(graph: ProvenanceGraph, premise_signs: dict) -> bool:
    return all(graph.effective_voices([c for c, s in signs.items() if s is not None]) >= 2
               for signs in premise_signs.values())


def metrics(rows) -> dict:
    """rows: (trit, ground, certified). Accuracy is over determinations;
    coverage is over decisions. Kept separate on purpose."""
    decided = [(t, g, c) for t, g, c in rows if t in (T, F)]
    cert = [(t, g, c) for t, g, c in rows if c]
    cert_decided = [(t, g) for t, g, c in cert if t in (T, F)]
    return {
        "decision_accuracy_decided_pct": round(100.0 * sum(t == g for t, g, _ in decided) / len(decided), 1) if decided else 0.0,
        "certification_coverage_pct": round(100.0 * len(cert) / len(rows), 1) if rows else 0.0,
        "certified_accuracy_pct": round(100.0 * sum(t == g for t, g in cert_decided) / len(cert_decided), 1) if cert_decided else 0.0,
        "n_decided": len(decided),
    }


def main() -> None:
    out_dir = Path("ternary_fpga_lab/results")
    declared = build_declared()
    reference = build_reference()
    store = ProvenanceStore(declared)
    ledger = DecisionLedger(store)

    # Phase 1: register decisions at v1 (drifted graph).
    truth: Dict[str, tuple] = {}
    rows_v1 = []
    idx = 0
    for fault, n, seed0 in ((True, 150, 7100), (False, 100, 7600)):
        for k in range(n):
            rng = random.Random(seed0 + k)
            sc = gen_scenario(rng, fault)
            did = f"D{idx}"; idx += 1
            rec = ledger.register(did, node=5, trit=sc["thought_trit5"],
                                  premise_signs=sc["premise_signs"])
            truth[did] = (sc["thought_trit5"], sc["ground_trit5"])
            rows_v1.append((sc["thought_trit5"], sc["ground_trit5"], rec.status == CERTIFIED))
    m_v1 = metrics(rows_v1)
    certified_v1 = {d for d, r in ledger.records.items() if r.status == CERTIFIED}

    # Phase 2: reconcile (audit proposals, correlation flag, re-surveys).
    report = compare_graphs(store.graph, reference)
    for p in report.proposals:
        store.submit(p); store.approve(p.proposal_id, approver="eng.ivanov"); store.apply(p.proposal_id)
    corr = correlation_proposal("PROP-LOG1", [THOUGHT, IMAGE], basis_ref="co-failure log 47/50")
    store.submit(corr)
    try:
        store.approve("PROP-LOG1", approver="eng.ivanov")
    except ValueError:
        pass
    store.approve("PROP-LOG1", approver="eng.ivanov", physical_evidence_ref="inspection ELC-221")
    store.apply("PROP-LOG1")
    for i, sid in enumerate(["S_TEL", "S_B", "S_AUX"]):
        pid = f"PROP-SURV{i}"
        store.submit(DependencyProposal(pid, MARK_SURVEYED, MANUAL,
                                        basis_ref=f"re-survey ticket {40 + i}", subject_id=sid))
        store.approve(pid, approver="eng.ivanov"); store.apply(pid)
    v_reconciled = store.version

    fate = Counter()
    for did in certified_v1:
        rec = ledger.records[did]
        t, g = truth[did]
        wrong = t in (T, F) and t != g
        if rec.status == INVALIDATED:
            fate["invalidated_wrong (false certification caught)"] += int(wrong)
            fate["invalidated_right (stale but correct)"] += int(not wrong)
        else:
            fate["still_certified"] += 1

    # Phase 3: fresh decisions under the reconciled graph.
    rows_v12 = []
    for fault, n, seed0 in ((True, 150, 7100), (False, 100, 7600)):
        for k in range(n):
            rng = random.Random(seed0 + k)
            sc = gen_scenario(rng, fault)
            rows_v12.append((sc["thought_trit5"], sc["ground_trit5"],
                             certify(store.graph, sc["premise_signs"])))
    m_v12 = metrics(rows_v12)

    # Phase 4: rollback to v1 content; certifications must restore.
    store.rollback(to_version=1, approver="eng.ivanov")
    restored = sum(1 for d in certified_v1 if ledger.records[d].status == CERTIFIED)

    example_id = next((d for d in sorted(certified_v1)
                       if truth[d][0] in (T, F) and truth[d][0] != truth[d][1]), None)
    summary = {
        "phase1_v1_drifted": m_v1,
        "phase3_v12_reconciled": m_v12,
        "registered_decisions": idx,
        "certified_at_v1": len(certified_v1),
        "fate_of_v1_certified_after_reconciliation": dict(fate),
        "invalidated_share_of_certified_pct": round(
            100.0 * sum(v for k2, v in fate.items() if k2.startswith("invalidated")) / len(certified_v1), 1),
        "restored_after_rollback_pct": round(100.0 * restored / len(certified_v1), 1),
        "graph_version_reconciled": v_reconciled,
        "graph_version_after_rollback": store.version,
        "example_explanation": ledger.explain(example_id) if example_id else [],
        "example_decision": example_id,
    }
    print(json.dumps(summary, indent=1, ensure_ascii=False))

    payload = {
        "scope": "Synthetic drifted graph + rail faults (stage 11 setup). Determined value = Belnap "
                 "graph output; certification = >=2 certified voices on load-bearing premises under "
                 "the graph version in force. Human review simulated by explicit approvals.",
        "summary": summary,
    }
    with open(out_dir / "decision_revalidation_results.json", "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)

    fig, axes = plt.subplots(1, 2, figsize=(13, 4.8), dpi=160)
    ax = axes[0]
    cats = ["Decision accuracy\n(decided determinations)", "Certification coverage\n(decisions certified)",
            "Accuracy of the\ncertified subset"]
    keys = ["decision_accuracy_decided_pct", "certification_coverage_pct", "certified_accuracy_pct"]
    x = np.arange(3); w = 0.34
    for i, (m, lab) in enumerate(((m_v1, "Graph v1 (drifted)"), (m_v12, f"Graph v{v_reconciled} (reconciled)"))):
        vals = [m[k] for k in keys]
        bars = ax.bar(x + (i - 0.5) * w, vals, width=w, label=lab)
        for b in bars:
            ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 1, f"{b.get_height():.0f}",
                    ha="center", va="bottom", fontsize=8)
    ax.set_xticks(x); ax.set_xticklabels(cats, fontsize=8)
    ax.set_ylim(0, 115); ax.set_ylabel("%")
    ax.set_title("Accuracy is not coverage: the two metrics separate")
    ax.grid(axis="y", alpha=0.35, linestyle="--"); ax.legend(fontsize=8)

    ax2 = axes[1]
    wrong = fate["invalidated_wrong (false certification caught)"]
    right = fate["invalidated_right (stale but correct)"]
    still = fate["still_certified"]
    bars = ax2.bar([0, 1, 2], [100.0 * wrong / len(certified_v1), 100.0 * right / len(certified_v1),
                              100.0 * still / len(certified_v1)], width=0.55)
    for b in bars:
        ax2.text(b.get_x() + b.get_width() / 2, b.get_height() + 1, f"{b.get_height():.0f}%",
                 ha="center", va="bottom", fontsize=8)
    ax2.set_xticks([0, 1, 2])
    ax2.set_xticklabels(["Invalidated:\nconclusion was WRONG\n(false cert. caught)",
                         "Invalidated:\nconclusion was RIGHT\n(stale cert.)",
                         "Still\ncertified"], fontsize=7.5)
    ax2.set_ylim(0, 115); ax2.set_ylabel("% of v1-certified decisions")
    ax2.set_title(f"Fate after reconciliation; rollback restores {summary['restored_after_rollback_pct']:.0f}%")
    ax2.grid(axis="y", alpha=0.35, linestyle="--")
    plt.tight_layout()
    plt.savefig(out_dir / "decision_revalidation_results.png", bbox_inches="tight")
    plt.close(fig)
    print(f"[done] wrote {out_dir / 'decision_revalidation_results.json'} and .png")


if __name__ == "__main__":
    main()
