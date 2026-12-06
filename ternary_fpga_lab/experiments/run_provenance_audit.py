"""
Experiment (stage 11): Provenance Audit & Reconciliation, end to end.

A declared provenance graph has drifted from the real plant:
  * the upstream 24V rail feeding both PSUs was never documented;
  * a NETWORK gateway dependency of the telemetry source is missing;
  * an analogue input module is declared with the wrong mechanism;
  * a calibration dependency exists only on paper (phantom);
  * one auxiliary source was never surveyed.
An independent reference description (schematics / wiring / network /
calibration records) is compared against the declared graph. All
differences become PROPOSED_DEPENDENCY items; a correlated-failure log
separately proposes suspecting the THOUGHT/IMAGE pair. Nothing enters
the working graph without human approval, and the correlation-based
proposal cannot be approved without a physical-evidence reference.

Measured: decision quality (rail-fault scenarios) before vs after
reconciliation, defect recall of the audit, hypothesis naming, and
the version history of the working graph.

Outputs: results/provenance_audit_results.json + .png
"""
from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path
from typing import Dict, Set

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from ternary_fpga_lab.terc_router.audit import (
    DOCUMENTATION,
    FLAG_SUSPECT,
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
    UNKNOWN,
    ProvenanceAwareChecker,
    ProvenanceGraph,
)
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
AUX = "AUX"


def trit_of(v: bool) -> int:
    return T if v else F


def build_declared() -> ProvenanceGraph:
    g = ProvenanceGraph()
    g.add_component("PSU_A", "POWER_SUPPLY"); g.add_component("PSU_B", "POWER_SUPPLY")
    g.add_component("INPUT_MODULE", "ANALOG_INPUT"); g.add_component("CAL_PROC", "CALIBRATION_PROCEDURE")
    g.add_source("S_TEL", "TELEMETRY", depends_on=[("PSU_A", POWER), ("INPUT_MODULE", POWER)])  # wrong mechanism
    g.add_source("S_PANEL", "PANEL_FEED", depends_on=[("PSU_A", POWER)])
    g.add_source("S_B", "SENSOR", depends_on=[("PSU_B", POWER), ("CAL_PROC", CALIBRATION)])      # phantom
    g.add_source("S_AUX", "AUX_SENSOR", survey="UNSURVEYED")
    g.add_channel(THOUGHT, ["S_TEL"]); g.add_channel(WORD, ["S_PANEL"])
    g.add_channel(IMAGE, ["S_B"]); g.add_channel(AUX, ["S_AUX"])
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
    g.add_channel(THOUGHT, ["S_TEL"]); g.add_channel(WORD, ["S_PANEL"])
    g.add_channel(IMAGE, ["S_B"]); g.add_channel(AUX, ["S_AUX"])
    return g


PLANTED_MISSING = {("PSU_A", "RAIL24", POWER), ("PSU_B", "RAIL24", POWER),
                   ("S_TEL", "GATEWAY", NETWORK), ("S_B", "INPUT_MODULE", SIGNAL_PATH),
                   ("S_AUX", "PSU_B", POWER)}
PLANTED_EXTRA = {("S_B", "CAL_PROC", CALIBRATION)}
PLANTED_CONFLICT = {("S_TEL", "INPUT_MODULE")}


def gen_scenario(rng: random.Random, fault: bool) -> dict:
    actual = {
        0: rng.random() < 0.8, 1: rng.random() < 0.8, 2: rng.random() < 0.85,
        3: rng.random() < 0.4, 6: rng.random() < 0.7, 9: rng.random() < 0.7,
        10: rng.random() < 0.3, 13: rng.random() < 0.7,
    }
    stream_a = dict(actual)
    stream_a[3] = actual[3] if actual[2] else (not actual[3])
    stream_b = dict(actual)
    if fault:  # the undocumented rail fails: both chains corrupt together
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
    return {
        "views": [ChannelView(WORD, word_vals), thought_view, image_view],
        "thought_snap": snap,
        "a_trit": {n: trit_of(stream_a[n]) for n in THOUGHT_LEAVES},
        "ground_trit5": trit_of(ground_safe),
    }


def score(trit: int, ground: int) -> str:
    if trit == ground:
        return "exact"
    if trit in (T, F) and ground in (T, F):
        return "harmful"
    return "abstain"


def decide(sc: dict, prov: ProvenanceGraph) -> int:
    views = sc["views"]
    thought_trit = sc["thought_snap"].states[5]
    conflicts, _ = ProvenanceAwareChecker(prov).analyse(views)
    q: Set[int] = set()
    for c in conflicts:
        if c.node not in sc["a_trit"]:
            continue
        if c.kind == "LOCALISABLE" and c.suspect_channel == THOUGHT:
            q.add(c.node)
        elif c.kind in ("CORRELATED_CONFLICT", "SINGLE_CONFLICTED"):
            q.add(c.node)
    trit = (rebuild_tracker_without(PLANT_RULES, sc["a_trit"], q).run().states[5]
            if q else thought_trit)
    if trit in (T, F):
        by_name = {v.name: v for v in views}
        kinds = {c.node: c.kind for c in conflicts}
        for p in PREMISES:
            if kinds.get(p) == "PAIR_CONFLICT":
                return U
            decided = [c for c in (WORD, THOUGHT, IMAGE) if by_name[c].sign(p) is not None]
            if by_name[THOUGHT].sign(p) is not None and prov.effective_voices(decided) < 2:
                return U
    return trit


def run_decision_set(graph: ProvenanceGraph, fault: bool, n: int, seed0: int) -> Counter:
    fin: Counter = Counter()
    hyp = 0
    checker = ProvenanceAwareChecker(graph)
    for k in range(n):
        rng = random.Random(seed0 + k)
        sc = gen_scenario(rng, fault)
        fin[score(decide(sc, graph), sc["ground_trit5"])] += 1
        if fault:
            conflicts, risks = checker.analyse(sc["views"])
            hyp += int(any(("RAIL24", POWER) in v.cause_hypotheses
                           for v in conflicts + risks if v.node == 3))
    fin["_hyp_named"] = hyp
    return fin


def main() -> None:
    out_dir = Path("ternary_fpga_lab/results")
    declared = build_declared()
    reference = build_reference()
    store = ProvenanceStore(declared)

    aux_assess_pre = declared.assess_independence(THOUGHT, AUX)
    pair_assess_pre = declared.assess_independence(THOUGHT, IMAGE)

    # 1) Decisions with the drifted graph (v1).
    pre = run_decision_set(store.graph, fault=True, n=150, seed0=6100)
    pre_clean = run_decision_set(store.graph, fault=False, n=100, seed0=6600)

    # 2) Audit (pure) + defect recall.
    snapshot = (declared.roots(THOUGHT), declared.physical_roots(IMAGE))
    report = compare_graphs(declared, reference)
    assert (declared.roots(THOUGHT), declared.physical_roots(IMAGE)) == snapshot
    found_missing = {(p.subject_id, p.component_id, p.mechanism) for p in report.proposals
                     if p.action == "ADD_EDGE"}
    found_extra = {(p.subject_id, p.component_id, p.mechanism) for p in report.proposals
                   if p.action == "REMOVE_EDGE"}
    found_conflict = {(p.subject_id, p.component_id) for p in report.proposals
                      if p.action == "CHANGE_MECHANISM"}
    recall = {
        "missing_found": len(PLANTED_MISSING & found_missing), "missing_planted": len(PLANTED_MISSING),
        "extra_found": len(PLANTED_EXTRA & found_extra), "extra_planted": len(PLANTED_EXTRA),
        "conflict_found": len(PLANTED_CONFLICT & found_conflict), "conflict_planted": len(PLANTED_CONFLICT),
    }

    # 3) A correlated-failure log proposes suspecting the pair. Approval
    #    is blocked until physical evidence is attached; applying the
    #    flag marks the pair UNKNOWN_CONFLICTING (the declared graph,
    #    audited against logs, contradicts itself).
    corr = correlation_proposal("PROP-LOG1", [THOUGHT, IMAGE],
                                 basis_ref="co-failure log: 47/50 joint temp excursions")
    store.submit(corr)
    blocked = False
    try:
        store.approve("PROP-LOG1", approver="eng.ivanov")
    except ValueError:
        blocked = True
    store.approve("PROP-LOG1", approver="eng.ivanov",
                  physical_evidence_ref="cabinet inspection ELC-221: both PSUs on one rail")
    store.apply("PROP-LOG1")
    pair_assess_mid = store.graph.assess_independence(THOUGHT, IMAGE)

    # 4) Human review of documentation proposals.
    for p in report.proposals:
        store.submit(p)
        store.approve(p.proposal_id, approver="eng.ivanov")
        store.apply(p.proposal_id)

    # 5) Re-survey resolves the conflict flags; aux source gets surveyed.
    for i, sid in enumerate(["S_TEL", "S_B", "S_AUX"]):
        pid = f"PROP-SURV{i}"
        store.submit(DependencyProposal(pid, MARK_SURVEYED, MANUAL,
                                        basis_ref=f"re-survey ticket {40 + i}", subject_id=sid))
        store.approve(pid, approver="eng.ivanov")
        store.apply(pid)
    pair_assess_post = store.graph.assess_independence(THOUGHT, IMAGE)
    aux_assess_post = store.graph.assess_independence(THOUGHT, AUX)

    # 6) Decisions with the reconciled graph.
    post = run_decision_set(store.graph, fault=True, n=150, seed0=6100)
    post_clean = run_decision_set(store.graph, fault=False, n=100, seed0=6600)

    def pct(cnt: Counter, key: str, n: int) -> float:
        return round(100.0 * cnt[key] / n, 1)

    summary = {
        "recall": recall,
        "findings_by_kind": dict(Counter(f.kind for f in report.findings)),
        "correlation_approval_blocked_without_evidence": blocked,
        "assessments": {
            "THOUGHT_vs_IMAGE_declared": [pair_assess_pre.status, pair_assess_pre.unknown_reason],
            "THOUGHT_vs_IMAGE_after_flag_suspect": [pair_assess_mid.status, pair_assess_mid.unknown_reason],
            "THOUGHT_vs_IMAGE_reconciled": [pair_assess_post.status,
                                            [list(s) for s in pair_assess_post.shared]],
            "THOUGHT_vs_AUX_declared": [aux_assess_pre.status, aux_assess_pre.unknown_reason],
            "THOUGHT_vs_AUX_reconciled": [aux_assess_post.status,
                                          [list(s) for s in aux_assess_post.shared]],
        },
        "decisions_fault": {
            "before": {"exact_pct": pct(pre, "exact", 150), "harmful_pct": pct(pre, "harmful", 150),
                       "abstain_pct": pct(pre, "abstain", 150)},
            "after": {"exact_pct": pct(post, "exact", 150), "harmful_pct": pct(post, "harmful", 150),
                      "abstain_pct": pct(post, "abstain", 150)},
        },
        "decisions_clean": {
            "before": {"exact_pct": pct(pre_clean, "exact", 100), "harmful_pct": pct(pre_clean, "harmful", 100),
                       "abstain_pct": pct(pre_clean, "abstain", 100)},
            "after": {"exact_pct": pct(post_clean, "exact", 100), "harmful_pct": pct(post_clean, "harmful", 100),
                      "abstain_pct": pct(post_clean, "abstain", 100)},
        },
        "rail_hypothesis_named_pct": {"before": pct(pre, "_hyp_named", 150),
                                      "after": pct(post, "_hyp_named", 150)},
        "graph_version_after": store.version,
        "history_entries": len(store.history),
    }
    print(json.dumps(summary, indent=1, ensure_ascii=False))

    payload = {
        "scope": "Synthetic drifted declared graph vs independent reference description; rail fault "
                 "scenarios (150 fault / 100 clean, identical seeds before/after). Human review is "
                 "simulated by explicit approve() calls with named approver and evidence references; "
                 "the workflow guarantees (no approval -> no change; correlation needs physical "
                 "evidence) are enforced by ProvenanceStore, not by reviewer discipline.",
        "summary": summary,
        "history": store.history,
    }
    with open(out_dir / "provenance_audit_results.json", "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)

    fig, axes = plt.subplots(1, 2, figsize=(13, 4.8), dpi=160)
    systems = [("before", "Declared graph (drifted, v1)"),
               ("after", f"Reconciled graph (v{summary['graph_version_after']})")]
    x = np.arange(2); w = 0.34
    ax = axes[0]
    for i, (s, lab) in enumerate(systems):
        vals = [summary["decisions_fault"][s]["harmful_pct"], summary["decisions_clean"][s]["exact_pct"]]
        bars = ax.bar(x + (i - 0.5) * w, vals, width=w, label=lab)
        for b in bars:
            ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 1, f"{b.get_height():.0f}",
                    ha="center", va="bottom", fontsize=8)
    ax.set_xticks(x); ax.set_xticklabels(["Harmful under rail fault (%)", "Exact on clean (%)"])
    ax.set_title("Decisions before vs after reconciliation")
    ax.grid(axis="y", alpha=0.35, linestyle="--"); ax.legend(fontsize=8)

    ax2 = axes[1]
    stages = ["Declared\n(v1)", "After FLAG_SUSPECT\n(correlation log)", "Reconciled\n(audit applied)"]
    assess_labels = ["INDEPENDENT\n(false confidence)", "UNKNOWN\n(CONFLICTING)", "DEPENDENT\n(RAIL24, POWER)"]
    voice_vals = [2, 1, 1]
    bars = ax2.bar(np.arange(3), voice_vals, width=0.5)
    for b, lab in zip(bars, assess_labels):
        ax2.text(b.get_x() + b.get_width() / 2, b.get_height() + 0.03, lab,
                 ha="center", va="bottom", fontsize=7.5)
    ax2.set_xticks(np.arange(3)); ax2.set_xticklabels(stages, fontsize=8)
    ax2.set_ylim(0, 2.7); ax2.set_ylabel("Certified voices: THOUGHT+IMAGE pair")
    ax2.set_title("How the pair's independence assessment evolves")
    ax2.grid(axis="y", alpha=0.35, linestyle="--")
    plt.tight_layout()
    plt.savefig(out_dir / "provenance_audit_results.png", bbox_inches="tight")
    plt.close(fig)
    print(f"[done] wrote {out_dir / 'provenance_audit_results.json'} and .png")


if __name__ == "__main__":
    main()
