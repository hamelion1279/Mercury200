"""
Experiment: TriChannel consistency (Word / Thought / Image).

World-first generation: a latent plant state is sampled; three
representations of it are then produced —
  WORD    : operator text claims (subset of propositions + a safety belief),
  THOUGHT : Belnap rule graph over sensor telemetry (the TERC tracker),
  IMAGE   : independent world-model predicates (thermal/shaft/flow style
            observations of the actual state, not via contact telemetry).
In fault scenarios exactly one channel is made to deviate on one node
(operator misreport / telemetry glitch / world-model misread).

Questions:
  1. Can the consistency checker localise the discrepancy (node, and in
     2-vs-1 patterns the suspect channel)?
  2. Does consistency-guided quarantine (rebuild Thought without the
     suspect telemetry node) improve the final SafeToRun decision vs
     Thought-only and vs naive Word-override fusion — especially turning
     wrong decided answers into Unknown (ASK) instead of harmful ones?

Scope: synthetic latent world + synthetic channels (no real LLM, camera
or plant in this sandbox). Belnap logic lives inside THOUGHT only; the
TriChannel layer compares representations and is not a truth logic.

Outputs: results/trichannel_results.json + .png
"""
from __future__ import annotations

import json
import random
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from ternary_fpga_lab.terc_router.evidence import PLANT_RULES, make_plant_tracker
from ternary_fpga_lab.terc_router.trichannel import (
    IMAGE,
    THOUGHT,
    WORD,
    ChannelView,
    ConsistencyChecker,
    rebuild_tracker_without,
)

T, F, U, B = 0b01, 0b10, 0b00, 0b11
THOUGHT_LEAVES = [0, 1, 2, 3, 6, 9, 10, 13]
IMAGE_NODES = [0, 1, 3, 6, 9, 10, 13]


def trit_of(v: bool) -> int:
    return T if v else F


def gen_scenario(rng: random.Random, fault_class: str) -> dict:
    pump = rng.random() < 0.8
    pressure = rng.random() < 0.8
    sensor_ok = rng.random() < 0.85
    temp_high = rng.random() < 0.4
    vib = rng.random() < 0.7
    oil = rng.random() < 0.7
    current_high = rng.random() < 0.3
    coolant = rng.random() < 0.7

    actual = {0: pump, 1: pressure, 2: sensor_ok, 3: temp_high, 6: vib,
              9: oil, 10: current_high, 13: coolant}
    # Contact-sensor reading: correct if the sensor is healthy, stuck otherwise.
    reading3 = temp_high if sensor_ok else (not temp_high)
    measured = dict(actual)
    measured[3] = reading3

    fault_channel: Optional[str] = None
    fault_node: Optional[int] = None

    # --- WORD: operator claims from gauges + a safety belief ---
    word_vals = {0: pump, 1: pressure, 3: reading3, 6: vib}
    if fault_class == "word":
        fault_node = rng.choice([0, 3, 6])
        word_vals[fault_node] = not word_vals[fault_node]
        fault_channel = WORD
    belief_safe = word_vals[0] and word_vals[1] and not word_vals[3]
    word_vals[5] = belief_safe

    # --- THOUGHT: telemetry facts (may glitch) ---
    thought_facts = dict(measured)
    if fault_class == "thought":
        fault_node = rng.choice([1, 3, 6, 10])
        thought_facts[fault_node] = not thought_facts[fault_node]
        fault_channel = THOUGHT

    # --- IMAGE: independent world-model predicates on actual state ---
    image_vals = {n: actual[n] for n in IMAGE_NODES}
    if fault_class == "image":
        fault_node = rng.choice([0, 3, 6])
        image_vals[fault_node] = not image_vals[fault_node]
        fault_channel = IMAGE

    # Random abstentions (missing reports), identical protocol per channel.
    def drop(d: Dict[int, bool], p: float = 0.08) -> Dict[int, bool]:
        return {n: v for n, v in d.items() if rng.random() > p}

    word_view = ChannelView(WORD, {n: trit_of(v) for n, v in drop(word_vals).items()})
    image_view = ChannelView(IMAGE, {n: trit_of(v) for n, v in drop(image_vals).items()})

    tracker = make_plant_tracker()
    for n in THOUGHT_LEAVES:
        tracker.assert_fact(n, thought_facts[n])
    thought_snap = tracker.run()
    obs_nodes = [0, 1, 3, 5, 6, 9, 10, 13, 4]
    thought_view = ChannelView(THOUGHT, {n: thought_snap.states[n] for n in obs_nodes})

    ground_safe = pump and pressure and not temp_high
    return {
        "fault_class": fault_class,
        "fault_channel": fault_channel,
        "fault_node": fault_node,
        "word": word_view,
        "thought": thought_view,
        "image": image_view,
        "tracker": tracker,
        "thought_snap": thought_snap,
        "thought_facts_trit": {n: trit_of(thought_facts[n]) for n in THOUGHT_LEAVES},
        "ground_trit5": trit_of(ground_safe),
    }


def final_decisions(sc: dict, checker: ConsistencyChecker) -> Tuple[dict, list]:
    views = [sc["word"], sc["thought"], sc["image"]]
    discs = checker.compare(views)
    thought_trit = sc["thought_snap"].states[5]

    # Baseline 2: word belief overrides Thought when the operator decided.
    wsign = sc["word"].sign(5)
    word_override = (T if wsign == +1 else F) if wsign is not None else thought_trit

    # TriChannel: quarantine suspect Thought telemetry nodes, rebuild, rerun.
    suspect_nodes = {d.node for d in discs if d.suspect_channel == THOUGHT}
    suspect_nodes &= set(sc["thought_facts_trit"].keys())
    if suspect_nodes:
        repaired = rebuild_tracker_without(PLANT_RULES, sc["thought_facts_trit"], suspect_nodes)
        tri_trit = repaired.run().states[5]
    else:
        tri_trit = thought_trit

    return {
        "thought_only": thought_trit,
        "word_override": word_override,
        "trichannel_repair": tri_trit,
    }, discs


def score(trit: int, ground: int) -> str:
    if trit == ground:
        return "exact"
    if trit in (T, F) and ground in (T, F):
        return "harmful"
    return "abstain"


def main() -> None:
    out_dir = Path("ternary_fpga_lab/results")
    checker = ConsistencyChecker()
    classes = ["none", "word", "thought", "image"]
    per_class: Dict[str, Dict[str, Counter]] = {
        c: {s: Counter() for s in ("thought_only", "word_override", "trichannel_repair")}
        for c in classes
    }
    loc = Counter()
    examples = []

    rng_master = random.Random(4242)
    for ci, fclass in enumerate(classes):
        for k in range(100):
            rng = random.Random(rng_master.randrange(1 << 30))
            sc = gen_scenario(rng, fclass)
            finals, discs = final_decisions(sc, checker)

            for sysname, trit in finals.items():
                per_class[fclass][sysname][score(trit, sc["ground_trit5"])] += 1

            if fclass == "none":
                loc["false_alarm"] += int(bool(discs))
                loc["clean_total"] += 1
            else:
                node_hit = any(d.node == sc["fault_node"] for d in discs)
                exact_hit = any(d.node == sc["fault_node"] and d.suspect_channel == sc["fault_channel"]
                                for d in discs)
                loc["node_localised"] += int(node_hit)
                loc["channel_localised"] += int(exact_hit)
                loc["fault_total"] += 1
                if fclass == "thought" and k == 0:
                    examples.append({
                        "fault": f"telemetry glitch on node {sc['fault_node']}",
                        "discrepancies": [
                            {"node": d.node, "signs": d.signs, "suspect": d.suspect_channel, "kind": d.kind}
                            for d in discs
                        ],
                        "thought_only_trit5": finals["thought_only"],
                        "repaired_trit5": finals["trichannel_repair"],
                        "ground_trit5": sc["ground_trit5"],
                    })

    summary = {}
    for c in classes:
        summary[c] = {}
        for s, cnt in per_class[c].items():
            n = sum(cnt.values())
            summary[c][s] = {
                "exact_pct": round(100.0 * cnt["exact"] / n, 1),
                "harmful_pct": round(100.0 * cnt["harmful"] / n, 1),
                "abstain_pct": round(100.0 * cnt["abstain"] / n, 1),
            }
    overall = {}
    for s in ("thought_only", "word_override", "trichannel_repair"):
        tot = Counter()
        for c in classes:
            tot.update(per_class[c][s])
        n = sum(tot.values())
        overall[s] = {k2: round(100.0 * tot[k2] / n, 1) for k2 in ("exact", "harmful", "abstain")}
        overall[s] = {"exact_pct": overall[s]["exact"], "harmful_pct": overall[s]["harmful"],
                      "abstain_pct": overall[s]["abstain"]}

    loc_summary = {
        "node_localisation_pct": round(100.0 * loc["node_localised"] / loc["fault_total"], 1),
        "channel_localisation_pct": round(100.0 * loc["channel_localised"] / loc["fault_total"], 1),
        "false_alarm_pct_on_clean": round(100.0 * loc["false_alarm"] / loc["clean_total"], 1),
    }
    print(f"[localisation] {loc_summary}")
    for c in classes:
        print(f"[{c:8s}] " + " | ".join(
            f"{s}: exact={summary[c][s]['exact_pct']}% harmful={summary[c][s]['harmful_pct']}% abstain={summary[c][s]['abstain_pct']}%"
            for s in summary[c]))
    print(f"[overall] {overall}")

    payload = {
        "scope": "Synthetic latent world; WORD=operator claims, THOUGHT=Belnap graph on telemetry, "
                 "IMAGE=independent world-model predicates. One fault injected per fault scenario "
                 "(100/class). Belnap logic lives inside THOUGHT only.",
        "localisation": loc_summary,
        "per_fault_class": summary,
        "overall": overall,
        "example_trace": examples,
    }
    with open(out_dir / "trichannel_results.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)

    fig, axes = plt.subplots(1, 2, figsize=(13, 4.6), dpi=160)
    systems = [("thought_only", "Thought only (TERC graph)"), ("word_override", "Word overrides"),
               ("trichannel_repair", "TriChannel + quarantine repair")]
    ax = axes[0]
    x = np.arange(len(classes)); w = 0.26
    for i, (s, lab) in enumerate(systems):
        vals = [summary[c][s]["harmful_pct"] for c in classes]
        bars = ax.bar(x + (i - 1) * w, vals, width=w, label=lab)
        for b in bars:
            if b.get_height() > 0:
                ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 0.4, f"{b.get_height():.0f}",
                        ha="center", va="bottom", fontsize=7.5)
    ax.set_xticks(x); ax.set_xticklabels(classes)
    ax.set_ylabel("Harmful decided-opposite SafeToRun (%)")
    ax.set_title("Harmful decisions by injected fault channel")
    ax.grid(axis="y", alpha=0.35, linestyle="--"); ax.legend(fontsize=8)

    ax2 = axes[1]
    for i, (s, lab) in enumerate(systems):
        vals = [summary[c][s]["exact_pct"] for c in classes]
        bars = ax2.bar(x + (i - 1) * w, vals, width=w, label=lab)
        for b in bars:
            ax2.text(b.get_x() + b.get_width() / 2, b.get_height() + 1, f"{b.get_height():.0f}",
                     ha="center", va="bottom", fontsize=7.5)
    ax2.set_xticks(x); ax2.set_xticklabels(classes)
    ax2.set_ylim(0, 112)
    ax2.set_ylabel("Exact SafeToRun trit (%)")
    ax2.set_title("Exact decisions by injected fault channel")
    ax2.grid(axis="y", alpha=0.35, linestyle="--"); ax2.legend(fontsize=8)
    plt.tight_layout()
    plt.savefig(out_dir / "trichannel_results.png", bbox_inches="tight")
    plt.close(fig)
    print(f"[done] wrote {out_dir / 'trichannel_results.json'} and .png")


if __name__ == "__main__":
    main()
