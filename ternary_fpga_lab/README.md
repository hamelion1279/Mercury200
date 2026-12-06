# TERC-16 — Belnap FPGA Epistemic Core + Neural-Agent Benchmarks

Experimental coupling of a neural language model with a dedicated FPGA
reasoning core. The FPGA does not generate text: it tracks, per proposition,
what the evidence actually supports — confirmed (+1), refuted (−1), unknown
(0), or contradictory (⊥) — and exposes masks/flags a host agent can use to
steer its next action.

> **Terminology & evidence discipline**
> * The 2-bit-per-node encoding is **Belnap's four-valued logic**
>   (`00` Neither/Unknown, `01` True, `10` False, `11` Both/⊥), historically
>   labelled "ternary" in this repo's file names.
> * Host verification here is **Yosys CXXRTL cycle-accurate RTL simulation**,
>   not physical FPGA switching. No board was attached in this environment.
> * `nextpnr-ice40` frequencies are **timing-model estimates** under the
>   stated constraint (12 MHz), not measurements.
> * "758 LUT" (v1 top) and "1,227 LC" (v2 board top) are outputs of specific
>   synthesis runs on specific RTL; utilisation % refers to the named
>   resource only (LC/BRAM/IO separately), never to "the whole chip".
> * Transformer/benchmark numbers characterise the described synthetic task
>   set; they are not evidence of general LLM superiority (an independent
>   audit with held-out generators is a separate stage).

## Stage 13: Decision Provenance & Replay — certificates as objects

Certification is an immutable `Certificate` (decision, graph version,
**policy version**, basis/premises hashes, logical issuance clock,
`revalidated_from` chain): revoked forever on model/policy change,
never reused — restoration always issues a new certificate
(`sim/test_decision_replay.py`, P1–P6, 15/15: replay at any graph
version, duplicate-delivery rejection, journal export/restart
recovery, old-cert unusable after re-certification, deterministic
`explain()`). At scale: replay reproduces 100% of v1 certificates
after all changes; a single-edge probe prices conservative
invalidation (195 revoked, precision 0%, 100% re-certified on the
next change) vs full reconciliation (precision 100%); a policy-only
change leaves 0 usable certificates. Details:
`docs/DECISION_REPLAY.md`, `results/decision_replay_results.*`.

## Stage 12: Decision Revalidation — model changes revoke certificates

Accuracy and certification are now separate metrics
(`DECISION_ACCURACY` vs `CERTIFICATION_COVERAGE`): stage 11's zero was
a coverage zero, not a reasoning zero. Decisions are registered in a
`DecisionLedger` with the provenance basis they rested on
(`terc_router/revalidation.py`, tests 9/9, R1–R3); every approved
model change or rollback auto-revalidates them. Fate of 195 decisions
certified under the drifted graph: reconciliation invalidates 100% —
64 had wrong values (false certifications caught), 131 were right but
stale (certificates revoked, conclusions intact); rollback restores
100%, full CERTIFIED→INVALIDATED→CERTIFIED history preserved. Under
the reconciled graph determination accuracy is unchanged (53.3%)
while coverage honestly drops 78% → 0%. Details:
`docs/DECISION_REVALIDATION.md`, `results/decision_revalidation_results.*`.

## Stage 11: Provenance Audit & Reconciliation

The declared graph is itself audited against an independent reference
description of the plant (`terc_router/audit.py`, tests 13/13).
UNKNOWN gains structured reasons (UNSURVEYED / INCOMPLETE /
CONFLICTING — different engineering tasks). Diffs become
PROPOSED_DEPENDENCY items; only human-approved proposals change the
versioned working graph, and correlation-based proposals additionally
require a physical-evidence reference — enforced in code, not by
reviewer discipline. End-to-end on a drifted graph (undocumented rail,
missing gateway edge, wrong mechanism, phantom calibration edge):
audit recall 7/7, harmful decisions 41.3% → 0% after reconciliation,
the rail named in 99.3% of fault scenarios — while clean exact
decisions honestly fall 48% → 0%, because the true graph has only one
certified voice and part of the old competence was false confidence.
Details: `docs/PROVENANCE_AUDIT.md`, `results/provenance_audit_results.*`.

## Stage 10: Common-Cause Fault Matrix F1–F7

Dependency edges are typed by mechanism (POWER / SIGNAL_PATH /
REFERENCE / NETWORK / CALIBRATION / ENVIRONMENT / SOFTWARE),
components chain upstream (two PSUs, one rail), and independence is
three-valued: INDEPENDENT / DEPENDENT / **UNKNOWN** — unsurveyed
ancestry certifies no voice. Matrix F1–F7 (shared PSU, shared rail,
shared input module, gateway, calibration, truly independent, unknown
dependency): the typed graph names the correct common-cause
*hypothesis* in 95–99% of F1–F5 fault scenarios and takes harmful
SafeToRun decisions from ~51–61% (blind declared provenance) to 0% in
every class — at the architectural price of refusing to certify
single-voice designs at all. F7's lesson: with one chain's ancestry
unsurveyed, no behaviour of the channels can certify two voices; the
fix is completing the provenance survey, not tuning. Details:
`docs/PROVENANCE.md` (stage 10 section),
`results/common_cause_matrix_results.*`.

## Stage 9: physical common cause — depth and shared fate

Provenance now tracks derivation kind/depth (direct / transformed /
paraphrase / inference) and physical ancestry (power supplies, panels,
sensor hardware). Scenario: both temperature sensors healthy, the
shared PSU faulty — telemetry, panel, LLM paraphrase and panel-vision
repeat one corrupted value (2.78 messages, 1.00 independent physical
voices). Naive declared provenance ("3 voices") names the common cause
in 0% of scenarios and leaves harmful decisions at ~49–59%; physical
provenance names PSU_MAIN in 100% (arm A) / 89% (arm B, with an
independent thermal witness) and takes harmful decisions to 0% — by
100% abstention under fault, the honest price of a one-voice
architecture. Details: `docs/PROVENANCE.md` (stage 9 section),
`results/physical_common_cause_results.*`.

## Stage 8: Provenance — independence is a property of sources

Channels are audited by a Provenance Graph (`terc_router/provenance.py`,
tests, all passing): roots per channel, effective independent voices,
correlated majorities reclassified as common-cause suspects,
single-root unanimity flagged. Degrading independence L0→L3
(independent → image-from-telemetry → word-paraphrases-thought →
single source): plain TriChannel channel-localisation collapses
79% → 0% → 0% → 0% (it blames the healthy channel), false unanimity
reaches 96% at L3, while provenance-aware decisions keep harmful
SafeToRun at 0–2% on every level by abstaining — and at L3 refuse to
certify any single-source verdict at all. Details:
`docs/PROVENANCE.md`, `results/provenance_results.*`.

## Stage 7: TriChannel — Word / Thought / Image consistency

Three representations of one situation (not a truth logic; Belnap stays
inside Thought): operator claims, the Belnap graph over telemetry, and
independent world-model predicates (`terc_router/trichannel.py`, tests
6/6). Checker localises injected single-channel faults at node 93.3% /
channel 78.3%; quarantine-by-rebuild cuts harmful SafeToRun decisions
5.2% → 0.5% overall (21% → 2% under telemetry faults) by converting
them to Unknown, while exact accuracy is unchanged (57 vs 58%) and
naive word-override fusion is both most exact (79%) and most harmful
(18%). Details: `docs/TRICHANNEL.md`, `results/trichannel_results.*`.

## Stage 6: extractor invariance (does the graph survive rephrasing?)

4 extractors × 4 phrasing styles, one validator, identical envelope
metadata (`experiments/run_extractor_invariance.py`,
`results/extractor_invariance_results.*`). Where extraction succeeds the
graph is perfectly stable (100% exact + action agreement); where surface
shift breaks extraction, exact match drops to 50–80% and all-16-condition
invariance is 0% — the validator guarantees authority, not completeness.
Degradation is mostly safe-directed (decided-opposite ≤1.5%, except the
polarity-flipping sloppy extractor at 8.7%). The metric also caught and
fixed a real substring bug ("coolant pump is on" ⊃ "pump is on",
maximal-munch suppression) and motivated `event_id` idempotency.
Details: `docs/EVIDENCE_INGESTION.md` §5.

## Stage 5: TERC Evidence Ingestion (PROPOSED_EVIDENCE)

An LLM (or any producer) may only *propose* evidence; a deterministic
validator (`terc_router/evidence.py`) checks ontology, derived-node ban,
source authority (envelope metadata — text can't upgrade itself),
modality, per-node freshness, and trust-ordered conflicts before any
commit reaches the Belnap graph. Extractor confidence never authorises
a commit. Tests: `sim/test_evidence_ingestion.py` (29/29). Experiment
(`results/evidence_ingestion_results.*`): validated pipeline 94.2% vs
naive commit-all 85.9% exact query-trit match over 240 adversarial
streams; 176 attack proposals committed naively vs 38 validated (all 38
intended Belnap conflict registrations, 0 unwanted). Real-LLM JSON contract in
`docs/EVIDENCE_INGESTION.md` — extraction here is a rule-based extractor
plus a trained neural surrogate (F1 ≈ 0.99/0.99 on held-out phrasings);
no real LLM is available in this sandbox.

## Stage 4: same text, changing external state (decisive ablation)

Paired counterfactuals (`experiments/run_state_change_experiment.py`,
`results/state_change_results.*`): identical text per scenario, only the
external Belnap/FPGA state changes (no update / decisive / conflicting /
sensor-fault). TERC router (h+e): **100%** action accuracy, sensitivity
1.00; router without e: **25% (chance)**, sensitivity 0; with e shuffled
across variants: **0%** — the router causally follows the external state.
Auxiliary subsystem preserved 300/300; exact ASK nodes come from the
symbolic controller (learned head F1=0 — kept symbolic by design).
Two-channel rule confirmed: `h = Transformer(x)`, `e = TERC(G)`, fused
only in the router. See `docs/TERC_ROUTER_ARCHITECTURE.md` §5, including
the circularity caveat (this proves channel separability, not discovery).

## Stage 3: TERC depth routing inside a Transformer (Qwen-TERC prototype)

Epistemic controller (`terc_router/`) steering *how much* a Transformer
computes: Belnap tracker → control signals (`CONTINUE/ASK_FOR_DATA/
REJECT_INFERENCE/ISOLATE_CONFLICT/RECHECK_SOURCE`) + 10-dim epistemic
features → Router-Tuning-style linear checkpoint routers between layer
groups of a Qwen3-layout model (`TercControlledLM`, backbone frozen).

Evidence split (strict): Qwen3 weights are **unavailable here** (HF
unreachable), so the Qwen3 wrapper is verified **structurally** on a
random-weight tiny Qwen3 (`sim/test_terc_controller.py`, incl. tracker↔FPGA-RTL
cross-validation on 150 random graphs), and quality/compute numbers come
from a small Transformer trained in-sandbox
(`experiments/run_terc_router_experiment.py`, `results/terc_router_results.*`).
Headline: confidence early-exit and both router variants beat full depth on
accuracy-per-layer; epistemic features did **not** help depth prediction
over hidden state alone (documented ablation) — the tracker's value is the
control semantics, not depth. Full design + interpretation:
`docs/TERC_ROUTER_ARCHITECTURE.md`.

## Stage 2: practical FPGA implementation — SPI v2.0

| Item | Value / file |
|---|---|
| Board top | `rtl/terc16_ice40_top.v` (reset sync, LED polarity, MISO tri-state) |
| SPI slave + register file | `rtl/terc16_spi.v` (`terc16_spi_regs`, oversampled SPI mode 0, f_SCK ≤ f_CLK/12) |
| Core | `rtl/terc16_bram_core.v` (unchanged; 16 nodes, 32 BRAM rules, fwd + contrapositive) |
| Protocol spec | `docs/SPI_PROTOCOL.md`, machine-readable `docs/register_map.json` |
| Pin constraints | `constraints/icebreaker.pcf` (SG48 reference board), `constraints/generic_sg48_template.pcf` |
| Host driver | `sim/spi_host.py` — `CxxrtlSpiTransport` (simulation) + `SpidevTransport` (real Pi) |
| Executable test | `sim/test_spi_link.py` — **27/27 pin-level checks pass** on the CXXRTL model |
| Verilog testbench | `sim/tb_terc16_spi_top.v` — same vectors for Icarus/Verilator (not executed in this sandbox: no event simulator available; Yosys parse-rejects testbench timing constructs) |
| Pi example | `sim/pi_spi_example.py` |
| Bring-up guide | `docs/HARDWARE_BRINGUP.md` |
| Build everything | `hw/build_and_test.sh` |
| PnR result (estimate) | 1,227/5,280 LC (23%), 2/30 BRAM, 8/39 IO, est. Fmax ≈ 17.3 MHz @ 12 MHz constraint — `results/pnr_icebreaker_spi.log`, `results/synthesis_summary.json` |
| Bitstream (iCEBreaker pins only) | `results/terc16_icebreaker.bin` (104,090 B) |

v1's top-level "SPI" was a system-clocked shift register without SCK; v2
replaces it with a real register-mapped SPI slave (ID/version registers,
STATUS/CONTROL, staged rule loading, error flags, busy discipline).
**v1 frames are incompatible with v2** — always check `ID='TC', VERSION=0x20`.

## Stage 1: architecture & benchmarks (previous work, unchanged)

* Parallel crossbar core `rtl/terc16_core.v` (10,264 LUT4 — does not fit UP5K
  with a host wrapper) vs BRAM sequential core (726 LUT4 standalone).
* PyTorch Transformer vs Boolean/Belnap engines on 400 synthetic epistemic
  tasks and a 100-episode closed-loop trajectory study:
  `experiments/run_benchmark.py`, `experiments/run_trajectory_and_plots.py`,
  charts/metrics in `results/`. Treat as in-distribution results pending
  independent audit.
* Full pipeline: `bash ternary_fpga_lab/reproduce_all.sh`

## Quick start (simulation only, no board)

```bash
bash ternary_fpga_lab/hw/build_and_test.sh   # synth + PnR + bitstream + 27 SPI checks (CXXRTL)
```
