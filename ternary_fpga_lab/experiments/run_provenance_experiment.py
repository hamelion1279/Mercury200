"""
Experiment (stage 8): TriChannel under gradually degraded channel
independence, audited by a Provenance Graph.

One latent plant world; three channels (WORD / THOUGHT / IMAGE). The
coupling between channels increases across four levels:

  L0 independent            WORD<-operator, THOUGHT<-telemetry, IMAGE<-world model
  L1 image_from_telemetry   IMAGE is built from the telemetry stream
  L2 word_paraphrases       WORD restates THOUGHT's conclusions
  L3 single_source          all three channels derive from the telemetry stream

In fault scenarios the single telemetry source glitches on one node
(1/3/6). As coupling grows, the same glitch corrupts more channels at
once — producing first mis-localisation, then false unanimity (all
channels agree, all wrong, checker silent).

Systems compared on the final SafeToRun decision:
  thought_only        : Belnap graph alone (stage 7 baseline)
  trichannel_repair   : plain consistency checker + quarantine (stage 7)
  provenance_aware    : provenance-aware checker — correlated majorities
                        are reclassified as common-cause suspects, and a
                        decided safety verdict requires >= 2 provenance-
                        independent voices on every load-bearing premise

Metrics per level: plain node/channel localisation, provenance
common-cause detection, false-unanimity rate (plain checker silent
while >= 2 channels agree on the wrong sign), exact/harmful/abstain of
the final decision, and the clean-scenario cost of the provenance gate.

Scope: synthetic world/channels; provenance graph is designer-supplied
system knowledge, not inferred.

Outputs: results/provenance_results.json + .png
"""
from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Set

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from ternary_fpga_lab.terc_router.evidence import PLANT_RULES, make_plant_tracker
from ternary_fpga_lab.terc_router.provenance import ProvenanceAwareChecker, ProvenanceGraph
from ternary_fpga_lab.terc_router.trichannel import (
    IMAGE,
    THOUGHT,
    WORD,
    ChannelView,
    ConsistencyChecker,
    rebuild_tracker_without,
    trit_sign,
)

T, F, U, B = 0b01, 0b10, 0b00, 0b11
THOUGHT_LEAVES = [0, 1, 2, 3, 6, 9, 10, 13]
IMAGE_NODES = [0, 1, 3, 6, 9, 10, 13]
OBS_NODES = [0, 1, 3, 5, 6, 9, 10, 13, 4]
PREMISES = [0, 1, 3]  # load-bearing premises of SafeToRun
LEVELS = ["L0_independent", "L1_image_from_telemetry", "L2_word_paraphrases", "L3_single_source"]
CORRUPTED = {
    "L0_independent": {THOUGHT},
    "L1_image_from_telemetry": {THOUGHT, IMAGE},
    "L2_word_paraphrases": {THOUGHT, WORD},
    "L3_single_source": {THOUGHT, WORD, IMAGE},
}


def trit_of(v: bool) -> int:
    return T if v else F


def build_provenance(level: str) -> ProvenanceGraph:
    g = ProvenanceGraph()
    g.add_source("S_TEL", "SENSOR_SUITE", "contact telemetry stream")
    g.add_source("S_OP", "OPERATOR", "operator gauges and claims")
    g.add_source("S_IMG", "WORLD_MODEL", "independent thermal/shaft world model")
    g.add_channel(THOUGHT, ["S_TEL"])
    if level == "L0_independent":
        g.add_channel(WORD, ["S_OP"]); g.add_channel(IMAGE, ["S_IMG"])
    elif level == "L1_image_from_telemetry":
        g.add_channel(WORD, ["S_OP"]); g.add_channel(IMAGE, ["S_TEL"])
    elif level == "L2_word_paraphrases":
        g.add_channel(WORD, [THOUGHT]); g.add_channel(IMAGE, ["S_IMG"])
    else:
        g.add_channel(WORD, ["S_TEL"]); g.add_channel(IMAGE, ["S_TEL"])
    return g


def gen_scenario(rng: random.Random, level: str, fault: bool) -> dict:
    actual = {
        0: rng.random() < 0.8, 1: rng.random() < 0.8, 2: rng.random() < 0.85,
        3: rng.random() < 0.4, 6: rng.random() < 0.7, 9: rng.random() < 0.7,
        10: rng.random() < 0.3, 13: rng.random() < 0.7,
    }
    # Physical sensor readings (what an operator's own gauges show): the
    # temperature reading is stuck iff the sensor itself is unhealthy.
    reading = dict(actual)
    reading[3] = actual[3] if actual[2] else (not actual[3])
    # Telemetry stream S_TEL delivered to consumers = readings + glitch.
    tel = dict(reading)
    fault_node: Optional[int] = None
    if fault:
        fault_node = rng.choice([1, 3, 6])
        tel[fault_node] = not tel[fault_node]  # the one glitching source

    def drop(d: Dict[int, bool]) -> Dict[int, bool]:
        return {n: v for n, v in d.items() if rng.random() > 0.08}

    # THOUGHT: Belnap graph over the telemetry stream.
    tracker = make_plant_tracker()
    for n in THOUGHT_LEAVES:
        tracker.assert_fact(n, tel[n])
    snap = tracker.run()
    thought_view = ChannelView(THOUGHT, {n: snap.states[n] for n in OBS_NODES})

    # IMAGE: independent world model, or telemetry-derived when coupled.
    img_src = tel if level in ("L1_image_from_telemetry", "L3_single_source") else actual
    image_view = ChannelView(IMAGE, {n: trit_of(v) for n, v in drop(img_src).items() if n in IMAGE_NODES})

    # WORD: operator claims; telemetry report in L3; THOUGHT paraphrase in L2.
    if level == "L2_word_paraphrases":
        word_vals = {n: thought_view.values[n] for n in (0, 1, 3, 5, 6) if n in thought_view.values}
        word_view = ChannelView(WORD, {n: v for n, v in word_vals.items() if rng.random() > 0.08})
    else:
        # Operator claims from own gauges (physical readings). In L3 the
        # operator's panel is fed by the same telemetry stream as everyone.
        op = reading if level != "L3_single_source" else tel
        claims = drop({0: op[0], 1: op[1], 3: op[3], 6: op[6]})
        word_vals = {n: trit_of(v) for n, v in claims.items()}
        word_vals[5] = trit_of(op[0] and op[1] and not op[3])
        word_view = ChannelView(WORD, word_vals)

    ground_safe = actual[0] and actual[1] and not actual[3]
    return {
        "views": [word_view, thought_view, image_view],
        "thought_snap": snap,
        "tel_trit": {n: trit_of(tel[n]) for n in THOUGHT_LEAVES},
        "actual": actual,
        "fault_node": fault_node,
        "ground_trit5": trit_of(ground_safe),
    }


def score(trit: int, ground: int) -> str:
    if trit == ground:
        return "exact"
    if trit in (T, F) and ground in (T, F):
        return "harmful"
    return "abstain"


def finals(sc: dict, level: str, prov: ProvenanceGraph) -> Dict[str, int]:
    views = sc["views"]
    thought_trit = sc["thought_snap"].states[5]
    out = {"thought_only": thought_trit}

    # Plain stage-7 repair.
    discs = ConsistencyChecker().compare(views)
    q = {d.node for d in discs if d.suspect_channel == THOUGHT} & set(sc["tel_trit"])
    out["trichannel_repair"] = (
        rebuild_tracker_without(PLANT_RULES, sc["tel_trit"], q).run().states[5] if q else thought_trit)

    # Provenance-aware: correlated conflicts quarantine the Thought leaf
    # fed by the suspect common root; then a corroboration gate.
    checker = ProvenanceAwareChecker(prov)
    conflicts, _risks = checker.analyse(views)
    q2: Set[int] = set()
    for c in conflicts:
        if c.node not in sc["tel_trit"]:
            continue
        if c.kind == "LOCALISABLE" and c.suspect_channel == THOUGHT:
            q2.add(c.node)
        elif c.kind == "CORRELATED_CONFLICT" and "S_TEL" in c.common_roots:
            q2.add(c.node)  # distrust the shared source for this node
        elif c.kind == "SINGLE_CONFLICTED" and c.suspect_channel == THOUGHT:
            q2.add(c.node)
    trit = (rebuild_tracker_without(PLANT_RULES, sc["tel_trit"], q2).run().states[5]
            if q2 else thought_trit)
    if trit in (T, F):
        by_name = {v.name: v for v in views}
        for p in PREMISES:
            decided = [c for c in (WORD, THOUGHT, IMAGE) if by_name[c].sign(p) is not None]
            if by_name[THOUGHT].sign(p) is not None and prov.effective_voices(decided) < 2:
                trit = U  # agreement here is a single voice: do not decide
                break
    out["provenance_aware"] = trit
    return out


def main() -> None:
    out_dir = Path("ternary_fpga_lab/results")
    systems = ["thought_only", "trichannel_repair", "provenance_aware"]
    results: Dict[str, dict] = {}
    examples: List[dict] = []

    for li, level in enumerate(LEVELS):
        prov = build_provenance(level)
        pchecker = ProvenanceAwareChecker(prov)
        base = ConsistencyChecker()
        fin_fault = {s: Counter() for s in systems}
        fin_clean = {s: Counter() for s in systems}
        det = Counter()
        for k in range(150):
            rng = random.Random(9100 + li * 1000 + k)
            sc = gen_scenario(rng, level, fault=True)
            f = finals(sc, level, prov)
            for s in systems:
                fin_fault[s][score(f[s], sc["ground_trit5"])] += 1
            fn = sc["fault_node"]
            ground_sign = +1 if sc["actual"][fn] else -1
            discs = base.compare(sc["views"])
            det["node_localised"] += int(any(d.node == fn for d in discs))
            det["channel_localised"] += int(any(
                d.node == fn and d.suspect_channel in CORRUPTED[level] for d in discs))
            decided_signs = [v.sign(fn) for v in sc["views"]]
            decided_signs = [s for s in decided_signs if s is not None]
            false_unanimity = (not any(d.node == fn for d in discs)
                               and len(decided_signs) >= 2
                               and len(set(decided_signs)) == 1
                               and decided_signs[0] != ground_sign)
            det["false_unanimity"] += int(false_unanimity)
            conflicts, risks = pchecker.analyse(sc["views"])
            cc = any(c.node == fn and c.kind == "CORRELATED_CONFLICT" and "S_TEL" in c.common_roots
                     for c in conflicts) or any(
                     r.node == fn and "S_TEL" in r.common_roots for r in risks)
            det["common_cause_detected"] += int(cc)
            if level == "L3_single_source" and k == 0:
                examples.append({
                    "level": level, "fault_node": fn,
                    "signs_at_fault_node": {v.name: v.sign(fn) for v in sc["views"]},
                    "ground_sign": ground_sign,
                    "plain_discrepancies": len(discs),
                    "finals": f, "ground_trit5": sc["ground_trit5"],
                })
        for k in range(100):
            rng = random.Random(5500 + li * 1000 + k)
            sc = gen_scenario(rng, level, fault=False)
            f = finals(sc, level, prov)
            for s in systems:
                fin_clean[s][score(f[s], sc["ground_trit5"])] += 1

        def pct(cnt: Counter, key: str) -> float:
            n = sum(cnt.values())
            return round(100.0 * cnt[key] / n, 1) if n else 0.0

        results[level] = {
            "static_effective_voices_3_channels": prov.effective_voices([WORD, THOUGHT, IMAGE]),
            "detection": {
                "node_localisation_pct": round(100.0 * det["node_localised"] / 150, 1),
                "channel_localisation_pct": round(100.0 * det["channel_localised"] / 150, 1),
                "false_unanimity_pct": round(100.0 * det["false_unanimity"] / 150, 1),
                "common_cause_detection_pct": round(100.0 * det["common_cause_detected"] / 150, 1),
            },
            "fault_finals": {s: {"exact_pct": pct(fin_fault[s], "exact"),
                                 "harmful_pct": pct(fin_fault[s], "harmful"),
                                 "abstain_pct": pct(fin_fault[s], "abstain")} for s in systems},
            "clean_finals": {s: {"exact_pct": pct(fin_clean[s], "exact"),
                                 "harmful_pct": pct(fin_clean[s], "harmful"),
                                 "abstain_pct": pct(fin_clean[s], "abstain")} for s in systems},
        }
        r = results[level]
        print(f"[{level}] voices={r['static_effective_voices_3_channels']} det={r['detection']}")
        for s in systems:
            print(f"    {s:18s} fault: exact={r['fault_finals'][s]['exact_pct']}% "
                  f"harmful={r['fault_finals'][s]['harmful_pct']}% abstain={r['fault_finals'][s]['abstain_pct']}% | "
                  f"clean: exact={r['clean_finals'][s]['exact_pct']}% harmful={r['clean_finals'][s]['harmful_pct']}% "
                  f"abstain={r['clean_finals'][s]['abstain_pct']}%")

    payload = {
        "scope": "Synthetic latent world; coupling levels L0..L3 degrade channel independence; "
                 "fault = single telemetry-source glitch on node 1/3/6 (150 fault + 100 clean per level). "
                 "Provenance graph is designer-supplied, not inferred.",
        "levels": results,
        "example_L3_false_unanimity": examples,
    }
    with open(out_dir / "provenance_results.json", "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)

    fig, axes = plt.subplots(1, 2, figsize=(13, 4.8), dpi=160)
    x = np.arange(len(LEVELS)); w = 0.26
    labels = {"thought_only": "Thought only", "trichannel_repair": "TriChannel (plain)",
              "provenance_aware": "Provenance-aware"}
    ax = axes[0]
    for i, s in enumerate(systems):
        vals = [results[l]["fault_finals"][s]["harmful_pct"] for l in LEVELS]
        bars = ax.bar(x + (i - 1) * w, vals, width=w, label=labels[s])
        for b in bars:
            if b.get_height() > 0:
                ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 0.5, f"{b.get_height():.0f}",
                        ha="center", va="bottom", fontsize=7.5)
    ax.set_xticks(x); ax.set_xticklabels([l.split("_")[0] + f"\n({results[l]['static_effective_voices_3_channels']} voices)"
                                          for l in LEVELS], fontsize=8)
    ax.set_ylabel("Harmful decided-opposite SafeToRun (%)")
    ax.set_title("Harmful decisions as channel independence degrades")
    ax.grid(axis="y", alpha=0.35, linestyle="--"); ax.legend(fontsize=8)

    ax2 = axes[1]
    fu = [results[l]["detection"]["false_unanimity_pct"] for l in LEVELS]
    cc = [results[l]["detection"]["common_cause_detection_pct"] for l in LEVELS]
    b1 = ax2.bar(x - 0.19, fu, width=0.38, label="False unanimity (plain checker silent)")
    b2 = ax2.bar(x + 0.19, cc, width=0.38, label="Common cause flagged (provenance)")
    for bars in (b1, b2):
        for b in bars:
            ax2.text(b.get_x() + b.get_width() / 2, b.get_height() + 1, f"{b.get_height():.0f}",
                     ha="center", va="bottom", fontsize=7.5)
    ax2.set_xticks(x); ax2.set_xticklabels([l.split("_")[0] for l in LEVELS])
    ax2.set_ylim(0, 115)
    ax2.set_ylabel("% of fault scenarios")
    ax2.set_title("Silent wrong agreement vs common-cause detection")
    ax2.grid(axis="y", alpha=0.35, linestyle="--"); ax2.legend(fontsize=8)
    plt.tight_layout()
    plt.savefig(out_dir / "provenance_results.png", bbox_inches="tight")
    plt.close(fig)
    print(f"[done] wrote {out_dir / 'provenance_results.json'} and .png")


if __name__ == "__main__":
    main()
