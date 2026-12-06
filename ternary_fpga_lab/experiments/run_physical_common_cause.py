"""
Experiment (stage 9): common-cause failure of physical infrastructure.

Scenario (both temperature sensors are healthy devices; the shared
power supply is not):
  THOUGHT : Belnap graph over telemetry from sensor No.1 (PSU_MAIN)
  WORD    : operator/LLM reporting the panel (panel shows telemetry)
  IMAGE   : Arm A — vision model analysing the same panel readings
            Arm B — independent thermal witness from sensor No.2 (PSU_BATT)

Two provenance views of the same system:
  naive declared graph : each subsystem names its own feed
                         (S_TEL / S_PANEL / S_VISION) -> 3 "voices";
  physical graph       : sources declare components (PSU_MAIN, PANEL_HW,
                         sensor hardware) -> the panel chain and the
                         telemetry chain share PSU_MAIN.

Faults: PSU_MAIN failure (corrupts the powered cluster identically) and,
as control, a single sensor-stream glitch. Clean scenarios measure the
abstention cost of each view.

Metric of interest besides exact/harmful/abstain: how many *independent
physical* confirmations support the temperature assertion (effective
voices under the physical graph) vs how many messages repeat it.

Outputs: results/physical_common_cause_results.json + .png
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

from ternary_fpga_lab.terc_router.evidence import PLANT_RULES, make_plant_tracker
from ternary_fpga_lab.terc_router.provenance import (
    PARAPHRASE,
    TRANSFORMED,
    ProvenanceAwareChecker,
    ProvenanceGraph,
)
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
OBS_NODES = [0, 1, 3, 5, 6, 9, 10, 13, 4]
PREMISES = [0, 1, 3]
ARMS = ["A_panel_coupled", "B_independent_witness"]


def trit_of(v: bool) -> int:
    return T if v else F


def build_graph(arm: str, physical: bool) -> ProvenanceGraph:
    g = ProvenanceGraph()
    if physical:
        g.add_component("PSU_MAIN", "POWER_SUPPLY", "shared plant power supply")
        g.add_component("PSU_BATT", "POWER_SUPPLY", "battery-backed supply")
        g.add_component("PANEL_HW", "DISPLAY_PANEL", "operator panel hardware")
        g.add_component("SENSOR1_HW", "SENSOR_HW", "temperature sensor No.1")
        g.add_component("SENSOR2_HW", "SENSOR_HW", "temperature sensor No.2")
        g.add_source("S_TEL", "TELEMETRY", "sensor No.1 telemetry", depends_on=["PSU_MAIN", "SENSOR1_HW"])
        g.add_source("S_PANEL", "PANEL_FEED", "panel feed", depends_on=["PSU_MAIN", "PANEL_HW"])
        g.add_source("S_VISION", "PANEL_ANALYTICS", "vision over panel", depends_on=["PSU_MAIN", "PANEL_HW"])
        g.add_source("S_THERMAL", "THERMAL_SENSOR", "sensor No.2 thermal", depends_on=["PSU_BATT", "SENSOR2_HW"])
    else:
        g.add_source("S_TEL", "TELEMETRY", "sensor No.1 telemetry")
        g.add_source("S_PANEL", "PANEL_FEED", "panel feed")
        g.add_source("S_VISION", "PANEL_ANALYTICS", "vision over panel")
        g.add_source("S_THERMAL", "THERMAL_SENSOR", "sensor No.2 thermal")
    g.add_channel(THOUGHT, ["S_TEL"])
    g.add_channel(WORD, ["S_PANEL"], kind=PARAPHRASE)
    g.add_channel(IMAGE, ["S_VISION"] if arm == "A_panel_coupled" else ["S_THERMAL"],
                  kind=TRANSFORMED)
    return g


def gen_scenario(rng: random.Random, arm: str, fault: str) -> dict:
    actual = {
        0: rng.random() < 0.8, 1: rng.random() < 0.8, 2: rng.random() < 0.85,
        3: rng.random() < 0.4, 6: rng.random() < 0.7, 9: rng.random() < 0.7,
        10: rng.random() < 0.3, 13: rng.random() < 0.7,
    }
    reading = dict(actual)
    reading[3] = actual[3] if actual[2] else (not actual[3])
    tel = dict(reading)
    if fault in ("psu", "sensor"):
        # PSU failure corrupts the whole powered cluster identically;
        # a sensor glitch corrupts the same stream at its origin. The
        # panel displays the telemetry stream, so WORD/IMAGE(panel)
        # inherit the corruption in Arm A.
        tel[3] = not tel[3]

    def drop(d):
        return {n: v for n, v in d.items() if rng.random() > 0.08}

    tracker = make_plant_tracker()
    for n in THOUGHT_LEAVES:
        tracker.assert_fact(n, tel[n])
    snap = tracker.run()
    thought_view = ChannelView(THOUGHT, {n: snap.states[n] for n in OBS_NODES})

    img_src = tel if arm == "A_panel_coupled" else actual
    image_view = ChannelView(IMAGE, {n: trit_of(v) for n, v in drop(img_src).items() if n in IMAGE_NODES})

    claims = drop({0: tel[0], 1: tel[1], 3: tel[3], 6: tel[6]})
    word_vals = {n: trit_of(v) for n, v in claims.items()}
    word_vals[5] = trit_of(tel[0] and tel[1] and not tel[3])
    word_view = ChannelView(WORD, word_vals)

    ground_safe = actual[0] and actual[1] and not actual[3]
    return {
        "views": [word_view, thought_view, image_view],
        "thought_snap": snap,
        "tel_trit": {n: trit_of(tel[n]) for n in THOUGHT_LEAVES},
        "actual": actual,
        "ground_trit5": trit_of(ground_safe),
    }


def score(trit: int, ground: int) -> str:
    if trit == ground:
        return "exact"
    if trit in (T, F) and ground in (T, F):
        return "harmful"
    return "abstain"


def decide(sc: dict, prov: ProvenanceGraph) -> int:
    """Quarantine + >=2 effective voices gate, under a given graph."""
    views = sc["views"]
    thought_trit = sc["thought_snap"].states[5]
    conflicts, _ = ProvenanceAwareChecker(prov).analyse(views)
    q: Set[int] = set()
    for c in conflicts:
        if c.node not in sc["tel_trit"]:
            continue
        if c.kind == "LOCALISABLE" and c.suspect_channel == THOUGHT:
            q.add(c.node)
        elif c.kind in ("CORRELATED_CONFLICT", "SINGLE_CONFLICTED"):
            q.add(c.node)  # Thought's ancestry for this node is implicated
    trit = (rebuild_tracker_without(PLANT_RULES, sc["tel_trit"], q).run().states[5]
            if q else thought_trit)
    if trit in (T, F):
        by_name = {v.name: v for v in views}
        kinds = {c.node: c.kind for c in conflicts}
        for p in PREMISES:
            if kinds.get(p) == "PAIR_CONFLICT":
                return U  # unresolved 1-vs-1 on a load-bearing premise: recheck, don't decide
            decided = [c for c in (WORD, THOUGHT, IMAGE) if by_name[c].sign(p) is not None]
            if by_name[THOUGHT].sign(p) is not None and prov.effective_voices(decided) < 2:
                return U
    return trit


def main() -> None:
    out_dir = Path("ternary_fpga_lab/results")
    results: Dict[str, dict] = {}
    base = ConsistencyChecker()

    for arm_idx, arm in enumerate(ARMS):
        g_naive = build_graph(arm, physical=False)
        g_phys = build_graph(arm, physical=True)
        phys_checker = ProvenanceAwareChecker(g_phys)
        naive_checker = ProvenanceAwareChecker(g_naive)
        entry = {
            "static_voices": {
                "naive_declared": g_naive.effective_voices([WORD, THOUGHT, IMAGE]),
                "physical": g_phys.effective_voices([WORD, THOUGHT, IMAGE]),
            },
            "channel_profiles_physical": {c: g_phys.profile(c) for c in (WORD, THOUGHT, IMAGE)},
        }
        for fault, n_scen, seed0 in (("psu", 150, 3100), ("sensor", 100, 7300), ("clean", 100, 9900)):
            fin = {s: Counter() for s in ("thought_only", "naive_declared", "physical")}
            det = Counter()
            voices3 = Counter()
            for k in range(n_scen):
                rng = random.Random(seed0 + arm_idx * 100000 + k)
                sc = gen_scenario(rng, arm, fault)
                fin["thought_only"][score(sc["thought_snap"].states[5], sc["ground_trit5"])] += 1
                fin["naive_declared"][score(decide(sc, g_naive), sc["ground_trit5"])] += 1
                fin["physical"][score(decide(sc, g_phys), sc["ground_trit5"])] += 1

                if fault != "clean":
                    fn = 3
                    ground_sign = +1 if sc["actual"][fn] else -1
                    discs = base.compare(sc["views"])
                    decided = [v for v in sc["views"] if v.sign(fn) is not None]
                    signs = [v.sign(fn) for v in decided]
                    det["false_unanimity"] += int(
                        not any(d.node == fn for d in discs) and len(signs) >= 2
                        and len(set(signs)) == 1 and signs[0] != ground_sign)
                    # Independent physical confirmations of the temp claim.
                    agreeing = [v.name for v in decided if v.sign(fn) == (signs[0] if signs else None)]
                    voices3["physical_voices_at_node3"] += g_phys.effective_voices([v.name for v in decided])
                    voices3["naive_voices_at_node3"] += g_naive.effective_voices([v.name for v in decided])
                    voices3["messages_at_node3"] += len(decided)
                    # Cause flags.
                    for name, chk in (("naive", naive_checker), ("physical", phys_checker)):
                        conflicts, risks = chk.analyse(sc["views"])
                        flagged = set()
                        for v in conflicts + risks:
                            flagged |= set(v.common_roots)
                        det[f"{name}_domain_flagged"] += int(bool(flagged))
                        if fault == "psu":
                            det[f"{name}_psu_named"] += int("PSU_MAIN" in flagged)
            def pct(cnt: Counter, key: str) -> float:
                n = sum(cnt.values())
                return round(100.0 * cnt[key] / n, 1) if n else 0.0
            entry[fault] = {
                "finals": {s: {"exact_pct": pct(fin[s], "exact"), "harmful_pct": pct(fin[s], "harmful"),
                               "abstain_pct": pct(fin[s], "abstain")} for s in fin},
            }
            if fault != "clean":
                entry[fault]["detection"] = {
                    "false_unanimity_pct": round(100.0 * det["false_unanimity"] / n_scen, 1),
                    "naive_domain_flagged_pct": round(100.0 * det["naive_domain_flagged"] / n_scen, 1),
                    "physical_domain_flagged_pct": round(100.0 * det["physical_domain_flagged"] / n_scen, 1),
                    "mean_messages_at_node3": round(voices3["messages_at_node3"] / n_scen, 2),
                    "mean_naive_voices_at_node3": round(voices3["naive_voices_at_node3"] / n_scen, 2),
                    "mean_physical_voices_at_node3": round(voices3["physical_voices_at_node3"] / n_scen, 2),
                }
                if fault == "psu":
                    entry[fault]["detection"]["physical_psu_named_pct"] = round(
                        100.0 * det["physical_psu_named"] / n_scen, 1)
                    entry[fault]["detection"]["naive_psu_named_pct"] = round(
                        100.0 * det["naive_psu_named"] / n_scen, 1)
        results[arm] = entry
        print(f"[{arm}] static voices naive={entry['static_voices']['naive_declared']} "
              f"physical={entry['static_voices']['physical']}")
        for fault in ("psu", "sensor", "clean"):
            f = entry[fault]["finals"]
            line = " | ".join(f"{s}: exact={f[s]['exact_pct']}% harmful={f[s]['harmful_pct']}% abstain={f[s]['abstain_pct']}%"
                              for s in f)
            print(f"  [{fault:6s}] {line}")
            if fault != "clean":
                print(f"           det={entry[fault]['detection']}")

    payload = {
        "scope": "Synthetic plant; both temp sensors healthy as devices. PSU fault corrupts the "
                 "powered cluster (telemetry + panel + panel-derived channels) identically on the "
                 "temperature node. Naive graph = per-subsystem declared feeds; physical graph adds "
                 "component ancestry. Provenance is declared, not inferred.",
        "arms": results,
    }
    with open(out_dir / "physical_common_cause_results.json", "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)

    fig, axes = plt.subplots(1, 2, figsize=(13, 4.8), dpi=160)
    systems = [("thought_only", "Thought only"), ("naive_declared", "Naive declared provenance"),
               ("physical", "Physical provenance")]
    x = np.arange(len(ARMS)); w = 0.26
    ax = axes[0]
    for i, (s, lab) in enumerate(systems):
        vals = [results[a]["psu"]["finals"][s]["harmful_pct"] for a in ARMS]
        bars = ax.bar(x + (i - 1) * w, vals, width=w, label=lab)
        for b in bars:
            if b.get_height() > 0:
                ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 0.4, f"{b.get_height():.0f}",
                        ha="center", va="bottom", fontsize=7.5)
    ax.set_xticks(x); ax.set_xticklabels(["A: image from panel\n(1 physical voice)", "B: independent thermal witness\n(2 physical voices)"], fontsize=8)
    ax.set_ylabel("Harmful decided-opposite SafeToRun (%)")
    ax.set_title("PSU common-cause failure: harmful decisions")
    ax.grid(axis="y", alpha=0.35, linestyle="--"); ax.legend(fontsize=8)

    ax2 = axes[1]
    cats = ["False unanimity\n(plain checker silent)", "Failure domain flagged\n(physical provenance)", "PSU named as\ncommon cause"]
    keys = ["false_unanimity_pct", "physical_domain_flagged_pct", "physical_psu_named_pct"]
    for i, arm in enumerate(ARMS):
        vals = [results[arm]["psu"]["detection"][k] for k in keys]
        bars = ax2.bar(np.arange(3) + (i - 0.5) * 0.38, vals, width=0.38,
                       label="Arm A" if i == 0 else "Arm B")
        for b in bars:
            ax2.text(b.get_x() + b.get_width() / 2, b.get_height() + 1, f"{b.get_height():.0f}",
                     ha="center", va="bottom", fontsize=7.5)
    ax2.set_xticks(np.arange(3)); ax2.set_xticklabels(cats, fontsize=8)
    ax2.set_ylim(0, 115)
    ax2.set_ylabel("% of PSU-fault scenarios")
    ax2.set_title("Detection under PSU failure")
    ax2.grid(axis="y", alpha=0.35, linestyle="--"); ax2.legend(fontsize=8)
    plt.tight_layout()
    plt.savefig(out_dir / "physical_common_cause_results.png", bbox_inches="tight")
    plt.close(fig)
    print(f"[done] wrote {out_dir / 'physical_common_cause_results.json'} and .png")


if __name__ == "__main__":
    main()
