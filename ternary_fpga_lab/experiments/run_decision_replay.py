"""
Experiment (stage 13): Decision Provenance & Replay — certificate
lifecycle at scale, with the metric split the architecture now owes:

  DECISION_ACCURACY            over ALL registered decisions (decided
                               determinations), whatever their status;
  CERTIFICATION_COVERAGE       share carrying an active certificate;
  CERTIFIED_DECISION_ACCURACY  accuracy inside the certified subset;
  INVALIDATION_PRECISION       of the revoked certificates, the share
                               whose grounds are genuinely gone under
                               the current model (the rest are revoked
                               conservatively: basis changed, voices
                               still sufficient — the measured price of
                               strict basis versioning).

Phase A: 250 decisions at the drifted v1 graph -> full stage-11
reconciliation -> rollback. Replay of every decision against the v1
snapshot and a journal export/restart round trip are verified.
Phase B: a single-edge change (probe) to price conservative
invalidation, then an unrelated change that re-certifies them.
Phase C: a policy-version change with the graph untouched.

Outputs: results/decision_replay_results.json + .png
"""
from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path
from typing import Dict, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from ternary_fpga_lab.terc_router.audit import (
    ADD_EDGE,
    DOCUMENTATION,
    MANUAL,
    MARK_SURVEYED,
    DependencyProposal,
    ProvenanceStore,
    compare_graphs,
    correlation_proposal,
)
from ternary_fpga_lab.terc_router.evidence import make_plant_tracker
from ternary_fpga_lab.terc_router.provenance import (
    CALIBRATION,
    NETWORK,
    POWER,
    SIGNAL_PATH,
    ProvenanceGraph,
)
from ternary_fpga_lab.terc_router.revalidation import (
    CERTIFIED,
    INVALIDATED,
    CertificateRevokedError,
    DecisionLedger,
)
from ternary_fpga_lab.terc_router.trichannel import IMAGE, THOUGHT, WORD, ChannelView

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
    return {"thought_trit5": snap.states[5], "premise_signs": premise_signs,
            "ground_trit5": trit_of(ground_safe)}


def register_batch(store, ledger, prefix: str) -> Dict[str, Tuple[int, int]]:
    truth: Dict[str, Tuple[int, int]] = {}
    idx = 0
    for fault, n, seed0 in ((True, 150, 7100), (False, 100, 7600)):
        for k in range(n):
            rng = random.Random(seed0 + k)
            sc = gen_scenario(rng, fault)
            did = f"{prefix}{idx}"; idx += 1
            ledger.register(did, node=5, trit=sc["thought_trit5"],
                            premise_signs=sc["premise_signs"])
            truth[did] = (sc["thought_trit5"], sc["ground_trit5"])
    return truth


def metric_split(ledger: DecisionLedger, truth: Dict[str, Tuple[int, int]]) -> dict:
    rows = [(rec.trit, truth[rec.decision_id][1], rec.status == CERTIFIED)
            for rec in ledger.records.values()]
    decided = [(t, g) for t, g, _ in rows if t in (T, F)]
    cert_decided = [(t, g) for t, g, c in rows if c and t in (T, F)]
    return {
        "DECISION_ACCURACY_all_pct": round(100.0 * sum(t == g for t, g in decided) / len(decided), 1),
        "CERTIFICATION_COVERAGE_pct": round(100.0 * sum(1 for _, _, c in rows if c) / len(rows), 1),
        "CERTIFIED_DECISION_ACCURACY_pct": round(
            100.0 * sum(t == g for t, g in cert_decided) / len(cert_decided), 1) if cert_decided else 0.0,
    }


def invalidation_precision(ledger: DecisionLedger) -> float:
    inv = [r for r in ledger.records.values() if r.status == INVALIDATED]
    if not inv:
        return 0.0
    genuinely = sum(1 for r in inv
                    if not ledger._evaluate(ledger.store.graph, r.premise_signs)[0])
    return round(100.0 * genuinely / len(inv), 1)


def apply_edge(store, pid, subject, comp, mech=POWER):
    if comp not in store.graph.components:
        store.graph.add_component(comp, "COMPONENT")
    store.submit(DependencyProposal(pid, ADD_EDGE, DOCUMENTATION, basis_ref="probe",
                                    subject_id=subject, component_id=comp, mechanism=mech))
    store.approve(pid, approver="eng.ivanov")
    store.apply(pid)


def main() -> None:
    out_dir = Path("ternary_fpga_lab/results")

    # ---- Phase A: full reconciliation lifecycle ----
    store = ProvenanceStore(build_declared())
    ledger = DecisionLedger(store)
    truth = register_batch(store, ledger, "A")
    split_v1 = metric_split(ledger, truth)
    certified_v1 = {d for d, r in ledger.records.items() if r.status == CERTIFIED}

    report = compare_graphs(store.graph, build_reference())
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
    split_v12 = metric_split(ledger, truth)
    prec_full = invalidation_precision(ledger)
    fate = Counter()
    for did in certified_v1:
        rec = ledger.records[did]
        t, g = truth[did]
        wrong = t in (T, F) and t != g
        if rec.status == INVALIDATED:
            fate["invalidated_wrong"] += int(wrong)
            fate["invalidated_right_stale"] += int(not wrong)
        else:
            fate["still_certified"] += 1

    with_v1_cert = [did for did in ledger.records
                    if any(c.decision_id == did and c.graph_version == 1
                           for c in ledger.certificates.values())]
    replay_ok = sum(1 for did in with_v1_cert
                    if ledger.replay(did, at_version=1)["matches_issued_certificate"])
    replay_pct = round(100.0 * replay_ok / len(with_v1_cert), 1) if with_v1_cert else 0.0

    blob = json.dumps({"store": store.export_state(), "ledger": ledger.export_state()},
                      ensure_ascii=False, sort_keys=True)
    state = json.loads(blob)
    store_b = ProvenanceStore.restore_state(state["store"])
    ledger_b = DecisionLedger.restore(store_b, state["ledger"])
    restart_identical = (
        all(ledger_b.records[d].status == ledger.records[d].status for d in ledger.records)
        and all(ledger_b.explain(d) == ledger.explain(d) for d in ledger.records))

    store.rollback(to_version=1, approver="eng.ivanov")
    restored = sum(1 for d in certified_v1 if ledger.records[d].status == CERTIFIED)
    cert_census = {
        "issued_total": len(ledger.certificates),
        "revoked_total": len(ledger._revoked),
        "active_at_end": sum(1 for r in ledger.records.values() if r.current_cert_id),
    }

    # ---- Phase B: single-edge probe (price of conservative invalidation) ----
    store2 = ProvenanceStore(build_declared())
    ledger2 = DecisionLedger(store2)
    register_batch(store2, ledger2, "B")
    certified_b = {d for d, r in ledger2.records.items() if r.status == CERTIFIED}
    apply_edge(store2, "PB-1", "S_PANEL", "GATEWAY")
    inv_b = {d for d, r in ledger2.records.items() if r.status == INVALIDATED}
    prec_probe = invalidation_precision(ledger2)
    apply_edge(store2, "PB-2", "S_AUX", "PSU_B")  # unrelated change
    recertified_b = sum(1 for d in inv_b if ledger2.records[d].status == CERTIFIED)

    # ---- Phase C: policy change, graph untouched ----
    store2.rollback(to_version=1, approver="eng.ivanov")
    # Rollback revoked the probe-era certificates (basis changed back);
    # one further approved change re-certifies under the restored basis.
    pid = "PC-0"
    store2.submit(DependencyProposal(pid, MARK_SURVEYED, MANUAL,
                                     basis_ref="re-survey ticket 99", subject_id="S_AUX"))
    store2.approve(pid, approver="eng.ivanov"); store2.apply(pid)
    certified_c = sum(1 for r in ledger2.records.values() if r.status == CERTIFIED)
    ledger2.set_policy("cert-policy/2")
    inv_by_policy = sum(1 for r in ledger2.records.values() if r.status == INVALIDATED)
    usable = 0
    for d, r in ledger2.records.items():
        try:
            ledger2.require_active_certificate(d)
            usable += 1
        except CertificateRevokedError:
            pass

    summary = {
        "phaseA_metric_split": {"v1_drifted": split_v1, "v12_reconciled": split_v12},
        "phaseA_fate_of_v1_certified": dict(fate),
        "INVALIDATION_PRECISION_full_reconciliation_pct": prec_full,
        "replay_at_v1_matches_issued_pct": replay_pct,
        "journal_restart_identical": restart_identical,
        "restored_after_rollback_pct": round(100.0 * restored / len(certified_v1), 1),
        "certificate_census_after_full_cycle": cert_census,
        "phaseB_single_edge_probe": {
            "certified_before": len(certified_b),
            "invalidated_by_one_edge": len(inv_b),
            "INVALIDATION_PRECISION_probe_pct": prec_probe,
            "recertified_on_unrelated_change_pct": round(100.0 * recertified_b / len(inv_b), 1) if inv_b else 0.0,
        },
        "phaseC_policy_change": {
            "certified_before_policy_change": certified_c,
            "invalidated_by_policy_alone": inv_by_policy,
            "usable_certificates_after": usable,
        },
    }
    print(json.dumps(summary, indent=1, ensure_ascii=False))

    payload = {
        "scope": "Synthetic stage-11 world. DECISION_ACCURACY is computed over ALL registered "
                 "decisions (decided determinations), never over the certified subset alone. "
                 "Certificates are immutable; restoration always issues a new certificate.",
        "summary": summary,
    }
    with open(out_dir / "decision_replay_results.json", "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)

    fig, axes = plt.subplots(1, 2, figsize=(13, 4.8), dpi=160)
    ax = axes[0]
    keys = ["DECISION_ACCURACY_all_pct", "CERTIFICATION_COVERAGE_pct", "CERTIFIED_DECISION_ACCURACY_pct"]
    cats = ["DECISION_ACCURACY\n(all decisions)", "CERTIFICATION_COVERAGE", "CERTIFIED_DECISION_ACCURACY"]
    x = np.arange(3); w = 0.34
    for i, (m, lab) in enumerate(((split_v1, "Graph v1 (drifted)"), (split_v12, "Graph v12 (reconciled)"))):
        vals = [m[k] for k in keys]
        bars = ax.bar(x + (i - 0.5) * w, vals, width=w, label=lab)
        for b in bars:
            ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 1, f"{b.get_height():.0f}",
                    ha="center", va="bottom", fontsize=8)
    ax.set_xticks(x); ax.set_xticklabels(cats, fontsize=8)
    ax.set_ylim(0, 115); ax.set_ylabel("%")
    ax.set_title("Three metrics, kept separate")
    ax.grid(axis="y", alpha=0.35, linestyle="--"); ax.legend(fontsize=8)

    ax2 = axes[1]
    probe = summary["phaseB_single_edge_probe"]
    vals = [prec_full, prec_probe, probe["recertified_on_unrelated_change_pct"],
            summary["restored_after_rollback_pct"]]
    bars = ax2.bar(np.arange(4), vals, width=0.55)
    for b in bars:
        ax2.text(b.get_x() + b.get_width() / 2, b.get_height() + 1, f"{b.get_height():.0f}%",
                 ha="center", va="bottom", fontsize=8)
    ax2.set_xticks(np.arange(4))
    ax2.set_xticklabels(["Invalidation precision\n(full reconciliation)",
                         "Invalidation precision\n(single-edge probe)",
                         "Probe-invalidated, re-certified\non unrelated change",
                         "Restored after\nrollback to v1"], fontsize=7.5)
    ax2.set_ylim(0, 118); ax2.set_ylabel("%")
    ax2.set_title("The price and the precision of conservative invalidation")
    ax2.grid(axis="y", alpha=0.35, linestyle="--")
    plt.tight_layout()
    plt.savefig(out_dir / "decision_replay_results.png", bbox_inches="tight")
    plt.close(fig)
    print(f"[done] wrote {out_dir / 'decision_replay_results.json'} and .png")


if __name__ == "__main__":
    main()
