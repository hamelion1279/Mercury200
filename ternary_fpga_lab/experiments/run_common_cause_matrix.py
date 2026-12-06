"""
Experiment (stage 10): Common-Cause Fault Matrix F1-F7.

Question: does the Provenance Graph correctly describe physical
reality — including the boundaries of its own knowledge?

  F1  two sensors, one PSU                  -> POWER hypothesis
  F2  two PSUs, one upstream 24V rail       -> POWER hypothesis (rail)
  F3  two sensors, one analogue input module-> SIGNAL_PATH hypothesis
  F4  two devices, one data gateway         -> NETWORK hypothesis
  F5  two devices, one calibration procedure-> CALIBRATION hypothesis
  F6  fully independent infrastructure      -> no common cause; localise
  F7  UNKNOWN dependency (ancestry of the second sensor chain was never
      surveyed; a hidden shared PSU fails)  -> independence must assess
      UNKNOWN and must not count as two voices

Channels in all classes: THOUGHT (Belnap graph, stream A telemetry),
WORD (panel claims from stream A), IMAGE (sensor chain B). Faults
corrupt stream A and, for common-cause classes, stream B identically
on the temperature node. Three systems share one decision policy
(quarantine + pair-abstain + >=2 certified voices gate); they differ
only in the provenance graph they consult:
  thought_only : no provenance
  blind        : declared feeds only, ancestry assumed complete
  typed        : typed physical graph (stage 10), conservative voices

Common causes are reported as typed *hypotheses* — localised failure
domains from the declared model, not proven faults.

Outputs: results/common_cause_matrix_results.json + .png
"""
from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path
from typing import Dict, Optional, Set, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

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
CLASSES = ["F1_one_psu", "F2_one_rail", "F3_one_input_module", "F4_one_gateway",
           "F5_one_calibration", "F6_independent", "F7_unknown_dependency"]
EXPECTED: Dict[str, Optional[Tuple[str, str]]] = {
    "F1_one_psu": ("PSU_X", POWER),
    "F2_one_rail": ("RAIL24", POWER),
    "F3_one_input_module": ("INPUT_MODULE", SIGNAL_PATH),
    "F4_one_gateway": ("GATEWAY", NETWORK),
    "F5_one_calibration": ("CAL_PROC", CALIBRATION),
    "F6_independent": None,
    "F7_unknown_dependency": None,
}
BOTH_STREAMS = {"F1_one_psu", "F2_one_rail", "F3_one_input_module",
                "F4_one_gateway", "F5_one_calibration", "F7_unknown_dependency"}


def trit_of(v: bool) -> int:
    return T if v else F


def build_graph(cls: str, typed: bool) -> ProvenanceGraph:
    g = ProvenanceGraph()
    if not typed:
        g.add_source("S_TEL", "TELEMETRY"); g.add_source("S_PANEL", "PANEL_FEED")
        g.add_source("S_B", "SENSOR_CHAIN_B")
    elif cls == "F1_one_psu":
        g.add_component("PSU_X", "POWER_SUPPLY")
        g.add_source("S_TEL", "TELEMETRY", depends_on=[("PSU_X", POWER)])
        g.add_source("S_PANEL", "PANEL_FEED", depends_on=[("PSU_X", POWER)])
        g.add_source("S_B", "SENSOR", depends_on=[("PSU_X", POWER)])
    elif cls == "F2_one_rail":
        g.add_component("RAIL24", "POWER_RAIL")
        g.add_component("PSU_A", "POWER_SUPPLY", depends_on=[("RAIL24", POWER)])
        g.add_component("PSU_B", "POWER_SUPPLY", depends_on=[("RAIL24", POWER)])
        g.add_source("S_TEL", "TELEMETRY", depends_on=[("PSU_A", POWER)])
        g.add_source("S_PANEL", "PANEL_FEED", depends_on=[("PSU_A", POWER)])
        g.add_source("S_B", "SENSOR", depends_on=[("PSU_B", POWER)])
    elif cls == "F3_one_input_module":
        g.add_component("INPUT_MODULE", "ANALOG_INPUT")
        for sid, kind in (("S_TEL", "TELEMETRY"), ("S_PANEL", "PANEL_FEED"), ("S_B", "SENSOR")):
            g.add_source(sid, kind, depends_on=[("INPUT_MODULE", SIGNAL_PATH)])
    elif cls == "F4_one_gateway":
        g.add_component("GATEWAY", "DATA_GATEWAY")
        for sid, kind in (("S_TEL", "TELEMETRY"), ("S_PANEL", "PANEL_FEED"), ("S_B", "SENSOR")):
            g.add_source(sid, kind, depends_on=[("GATEWAY", NETWORK)])
    elif cls == "F5_one_calibration":
        g.add_component("CAL_PROC", "CALIBRATION_PROCEDURE")
        for sid, kind in (("S_TEL", "TELEMETRY"), ("S_PANEL", "PANEL_FEED"), ("S_B", "SENSOR")):
            g.add_source(sid, kind, depends_on=[("CAL_PROC", CALIBRATION)])
    elif cls == "F6_independent":
        g.add_component("PSU_A", "POWER_SUPPLY"); g.add_component("PSU_B", "POWER_SUPPLY")
        g.add_component("PANEL_HW", "DISPLAY_PANEL")
        g.add_source("S_TEL", "TELEMETRY", depends_on=[("PSU_A", POWER)])
        g.add_source("S_PANEL", "PANEL_FEED", depends_on=[("PSU_A", POWER), ("PANEL_HW", SIGNAL_PATH)])
        g.add_source("S_B", "SENSOR", depends_on=[("PSU_B", POWER)])
    else:  # F7: chain B ancestry never surveyed (hidden shared PSU in reality)
        g.add_component("PSU_A", "POWER_SUPPLY")
        g.add_source("S_TEL", "TELEMETRY", depends_on=[("PSU_A", POWER)])
        g.add_source("S_PANEL", "PANEL_FEED", depends_on=[("PSU_A", POWER)])
        g.add_source("S_B", "SENSOR", ancestry_known=False)
    g.add_channel(THOUGHT, ["S_TEL"])
    g.add_channel(WORD, ["S_PANEL"])
    g.add_channel(IMAGE, ["S_B"])
    return g


def gen_scenario(rng: random.Random, cls: str, fault: bool) -> dict:
    actual = {
        0: rng.random() < 0.8, 1: rng.random() < 0.8, 2: rng.random() < 0.85,
        3: rng.random() < 0.4, 6: rng.random() < 0.7, 9: rng.random() < 0.7,
        10: rng.random() < 0.3, 13: rng.random() < 0.7,
    }
    stream_a = dict(actual)
    stream_a[3] = actual[3] if actual[2] else (not actual[3])  # sensor A reading
    stream_b = dict(actual)                                    # sensor B reads actual temp
    if fault:
        stream_a[3] = not stream_a[3]
        if cls in BOTH_STREAMS:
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


def main() -> None:
    out_dir = Path("ternary_fpga_lab/results")
    systems = ("thought_only", "blind", "typed")
    results: Dict[str, dict] = {}

    for ci, cls in enumerate(CLASSES):
        g_blind = build_graph(cls, typed=False)
        g_typed = build_graph(cls, typed=True)
        typed_checker = ProvenanceAwareChecker(g_typed)
        fin = {s: Counter() for s in systems}
        fin_clean = {s: Counter() for s in systems}
        det = Counter()
        expected = EXPECTED[cls]

        for k in range(150):
            rng = random.Random(4100 + ci * 100000 + k)
            sc = gen_scenario(rng, cls, fault=True)
            fin["thought_only"][score(sc["thought_snap"].states[5], sc["ground_trit5"])] += 1
            fin["blind"][score(decide(sc, g_blind), sc["ground_trit5"])] += 1
            fin["typed"][score(decide(sc, g_typed), sc["ground_trit5"])] += 1

            conflicts, risks = typed_checker.analyse(sc["views"])
            at3 = [v for v in conflicts + risks if v.node == 3]
            if expected is not None:
                det["hypothesis_correct"] += int(any(expected in v.cause_hypotheses for v in at3))
            else:
                det["any_hypothesis_at3"] += int(any(v.cause_hypotheses for v in at3))
            if cls == "F6_independent":
                det["faulty_chain_localised"] += int(any(
                    v.node == 3 and (v.kind == "CORRELATED_CONFLICT"
                                     or (v.kind == "LOCALISABLE" and v.suspect_channel in (THOUGHT, WORD)))
                    for v in conflicts))
            if cls == "F7_unknown_dependency":
                det["unknown_flagged"] += int(any(v.independence_unknown for v in at3))
                det["assess_unknown"] += int(
                    g_typed.assess_independence(THOUGHT, IMAGE).status == UNKNOWN)
            by_name = {v.name: v for v in sc["views"]}
            decided3 = [c for c in (WORD, THOUGHT, IMAGE) if by_name[c].sign(3) is not None]
            det["voices_typed_sum"] += g_typed.effective_voices(decided3)
            det["voices_blind_sum"] += g_blind.effective_voices(decided3)

        for k in range(100):
            rng = random.Random(8200 + ci * 100000 + k)
            sc = gen_scenario(rng, cls, fault=False)
            fin_clean["thought_only"][score(sc["thought_snap"].states[5], sc["ground_trit5"])] += 1
            fin_clean["blind"][score(decide(sc, g_blind), sc["ground_trit5"])] += 1
            fin_clean["typed"][score(decide(sc, g_typed), sc["ground_trit5"])] += 1

        def pct(cnt: Counter, key: str, n: int) -> float:
            return round(100.0 * cnt[key] / n, 1) if n else 0.0

        entry = {
            "expected_hypothesis": list(expected) if expected else None,
            "fault_finals": {s: {"exact_pct": pct(fin[s], "exact", 150),
                                 "harmful_pct": pct(fin[s], "harmful", 150),
                                 "abstain_pct": pct(fin[s], "abstain", 150)} for s in systems},
            "clean_finals": {s: {"exact_pct": pct(fin_clean[s], "exact", 100),
                                 "harmful_pct": pct(fin_clean[s], "harmful", 100),
                                 "abstain_pct": pct(fin_clean[s], "abstain", 100)} for s in systems},
            "mean_voices_at_node3": {
                "typed": round(det["voices_typed_sum"] / 150, 2),
                "blind": round(det["voices_blind_sum"] / 150, 2),
            },
        }
        if expected is not None:
            entry["hypothesis_correct_pct"] = round(100.0 * det["hypothesis_correct"] / 150, 1)
        if cls == "F6_independent":
            entry["faulty_chain_localised_pct"] = round(100.0 * det["faulty_chain_localised"] / 150, 1)
            entry["hypothesis_emitted_at3_pct"] = round(100.0 * det["any_hypothesis_at3"] / 150, 1)
        if cls == "F7_unknown_dependency":
            entry["independence_unknown_flag_pct"] = round(100.0 * det["unknown_flagged"] / 150, 1)
            entry["assess_unknown_pct"] = round(100.0 * det["assess_unknown"] / 150, 1)
        results[cls] = entry
        f = entry["fault_finals"]
        print(f"[{cls}] " + " | ".join(
            f"{s}: harmful={f[s]['harmful_pct']}% abstain={f[s]['abstain_pct']}%" for s in systems)
            + f" || voices typed={entry['mean_voices_at_node3']['typed']} blind={entry['mean_voices_at_node3']['blind']}"
            + (f" || hypothesis_correct={entry.get('hypothesis_correct_pct')}%" if expected else "")
            + (f" || chain_localised={entry.get('faulty_chain_localised_pct')}%" if cls == 'F6_independent' else "")
            + (f" || unknown_flag={entry.get('independence_unknown_flag_pct')}%" if cls == 'F7_unknown_dependency' else ""))

    payload = {
        "scope": "Synthetic plant, temperature-node fault matrix F1-F7 (150 fault + 100 clean per "
                 "class). Systems share one decision policy and differ only in the provenance graph "
                 "consulted. Common causes are typed hypotheses from the declared model, not proven "
                 "faults; confirming one needs independent diagnostic evidence.",
        "classes": results,
    }
    with open(out_dir / "common_cause_matrix_results.json", "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)

    fig, axes = plt.subplots(1, 2, figsize=(13, 4.8), dpi=160)
    labels = {"thought_only": "Thought only", "blind": "Blind declared provenance", "typed": "Typed provenance (stage 10)"}
    x = np.arange(len(CLASSES)); w = 0.26
    ax = axes[0]
    for i, s in enumerate(systems):
        vals = [results[c]["fault_finals"][s]["harmful_pct"] for c in CLASSES]
        bars = ax.bar(x + (i - 1) * w, vals, width=w, label=labels[s])
        for b in bars:
            if b.get_height() > 0:
                ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 1, f"{b.get_height():.0f}",
                        ha="center", va="bottom", fontsize=7)
    ax.set_xticks(x); ax.set_xticklabels([c.split("_")[0] for c in CLASSES])
    ax.set_ylabel("Harmful decided-opposite SafeToRun (%)")
    ax.set_title("Fault matrix: harmful decisions by fault class")
    ax.grid(axis="y", alpha=0.35, linestyle="--"); ax.legend(fontsize=8)

    ax2 = axes[1]
    det_vals, det_labels = [], []
    for c in CLASSES:
        if EXPECTED[c] is not None:
            det_vals.append(results[c]["hypothesis_correct_pct"]); det_labels.append("hypothesis\ncorrect")
        elif c == "F6_independent":
            det_vals.append(results[c]["faulty_chain_localised_pct"]); det_labels.append("faulty chain\nlocalised")
        else:
            det_vals.append(results[c]["independence_unknown_flag_pct"]); det_labels.append("independence\nUNKNOWN flagged")
    bars = ax2.bar(x, det_vals, width=0.55)
    for b, lab in zip(bars, det_labels):
        ax2.text(b.get_x() + b.get_width() / 2, b.get_height() + 1, f"{b.get_height():.0f}%",
                 ha="center", va="bottom", fontsize=7.5)
        ax2.text(b.get_x() + b.get_width() / 2, -11, lab, ha="center", va="top", fontsize=6.5)
    ax2.set_xticks(x); ax2.set_xticklabels([c.split("_")[0] for c in CLASSES])
    ax2.set_ylim(0, 118)
    ax2.set_ylabel("% of fault scenarios (typed system)")
    ax2.set_title("What the typed graph detects, per class")
    ax2.grid(axis="y", alpha=0.35, linestyle="--")
    plt.tight_layout()
    plt.savefig(out_dir / "common_cause_matrix_results.png", bbox_inches="tight")
    plt.close(fig)
    print(f"[done] wrote {out_dir / 'common_cause_matrix_results.json'} and .png")


if __name__ == "__main__":
    main()
