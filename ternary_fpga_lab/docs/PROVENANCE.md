# Provenance Graph: independence is a property of sources, not channels (Stage 8)

Stage 7 showed TriChannel localisation works *if* the three channels are
independent. This stage makes independence itself an auditable object.

## Model (`terc_router/provenance.py`, tests `sim/test_provenance.py` 27/27)

A `ProvenanceGraph` declares, per channel, what it derives from: original
sources (`S_TEL` telemetry suite, `S_OP` operator gauges, `S_IMG` world
model) or other channels (transitively). From it:

- `roots(channel)` — original sources a channel's values trace back to;
- `effective_voices(channels)` — how many channels are pairwise
  provenance-disjoint (agreement among them is real corroboration);
- `ProvenanceAwareChecker` re-interprets stage-7 discrepancies:
  - 2-vs-1 with **disjoint** roots → `LOCALISABLE` (odd channel suspect);
  - 2-vs-1 whose majority **shares a root** → `CORRELATED_CONFLICT`:
    the "majority" is one voice repeated; the suspect is the shared
    root (common cause), and the odd channel may be the only healthy one;
  - unanimous agreement tracing to **one root** → `FALSE_UNANIMITY_RISK`:
    nothing disagrees, yet agreement carries a single voice and must
    not be counted as confirmation.

Decision policy (`provenance_aware`): quarantine Thought leaves implicated
by localisable *or* common-cause conflicts, then a corroboration gate —
a decided SafeToRun verdict requires ≥ 2 effective voices on every
load-bearing premise (pump, pressure, temperature).

The graph is designer-supplied system knowledge (which sensor feeds which
pipeline), never inferred from the data being audited.

## Experiment: degrading independence (`run_provenance_experiment.py`)

One latent world; a single telemetry-source glitch (node 1/3/6) per fault
scenario; 150 fault + 100 clean scenarios per level.

| Level | Coupling | Voices | Node loc. (plain) | Channel loc. (plain) | False unanimity | Common cause flagged |
|---|---|---:|---:|---:|---:|---:|
| L0 | all independent | 3 | 98.0% | 79.3% | 0.0% | — (nothing correlated) |
| L1 | IMAGE built from telemetry | 2 | 93.3% | **0.0%** | 6.7% | 96.7% |
| L2 | WORD paraphrases THOUGHT | 2 | 88.7% | **0.0%** | 6.0% | 87.3% |
| L3 | all from one source | 1 | 0.0% | 0.0% | **96.0%** | 99.3% |

Final SafeToRun under source fault (exact / **harmful** / abstain):

| Level | Thought only | TriChannel (plain) | Provenance-aware |
|---|---|---|---|
| L0 | 32.7 / 26.7 / 40.7 | 26.7 / **2.7** / 70.7 | 26.7 / **2.0** / 71.3 |
| L1 | 32.0 / 22.7 / 45.3 | 32.0 / **22.7** / 45.3 | 21.3 / **0.0** / 78.7 |
| L2 | 46.7 / 12.7 / 40.7 | 46.7 / **12.7** / 40.7 | 32.7 / **1.3** / 66.0 |
| L3 | 44.7 / 17.3 / 38.0 | 44.7 / **17.3** / 38.0 | 0.0 / **0.0** / 100.0 |

## Interpretation

1. **Correlation silently breaks plain TriChannel — worse, it inverts
   it.** At L1/L2 the plain checker still "localises" the node (93/89%)
   but blames the *healthy* channel in 100% of majority cases (channel
   localisation 0.0%): the correlated majority outvotes the one correct
   channel, and quarantine-by-suspect does nothing. Voting among
   representations is only as sound as their provenance.
2. **Provenance converts mis-localisation into common-cause detection.**
   The same scenarios are flagged `CORRELATED_CONFLICT` with suspect
   root S_TEL in 97/87% of cases; quarantining the shared source's
   Thought leaf takes harmful decisions to 0.0/1.3% — again by trading
   decided answers for targeted abstention, not by being smarter.
3. **L3 is a design verdict.** With one root, plain channels unanimously
   agree on the wrong value in 96% of fault scenarios and no
   disagreement-based method can see anything. The provenance gate
   therefore refuses to certify *any* decided safety verdict (100%
   abstain, harmful 0%, exact 0% — clean scenarios included). A
   single-source architecture is not "less accurate"; it is
   **uncertifiable for corroborated decisions**. The fix is architectural
   (add a genuinely independent channel), not algorithmic.
4. **Abstention has a real cost, and it is now measured.** On clean
   scenarios the ≥2-voices gate drops exact decisions from 70% to 50%
   at L1/L2 (a premise whose independent witness dropped out cannot be
   corroborated). In a plant, an abstention that stops a process is
   itself an operational risk. The gate threshold is therefore a
   *risk-weighted policy choice*: require 2 voices for irreversible or
   safety-critical verdicts; for reversible ones, 1 voice + an explicit
   single-voice flag may be the right trade. What the provenance layer
   guarantees is that the trade is made *knowingly*, with the voice
   count attached to the decision.
5. **Granularity limitation (found while building this).** Provenance
   here is per channel, but real feeds mix roots per node (an operator
   panel may show telemetry for temperature and own gauges elsewhere).
   Per-(channel, node) provenance is the natural refinement; the root /
   voices machinery does not change.

Scope: synthetic world and channels; fault = single-source glitch;
provenance declared, not learned. Learning or verifying provenance from
system logs is an open direction, as is attaching voice counts to the
stage-5 evidence envelope (each committed fact could carry the number
of independent voices that corroborate it).

---

## Stage 9: derivation depth and shared physical fate

Stage 8 counted information roots. But independence has two more axes:

- **Derivation depth/kind.** A channel may observe directly, transform
  an observation, paraphrase another channel, or restate its inferences
  (`profile()`: kind + depth; paraphrase of a direct channel = depth 2).
  Depth does not by itself invalidate a channel — it tells the auditor
  how many re-encodings separate the claim from the world.
- **Physical ancestry.** Sources declare the infrastructure they depend
  on (power supplies, panels, sensor hardware). Two formally distinct
  sensors on one PSU are informationally independent but share a fate.
  `effective_voices(..., physical=True)` (the default) requires
  disjointness of information *and* physical roots;
  `common_physical_causes(channels)` names the components whose single
  failure explains a multi-channel fault.

### Experiment: one faulty power supply, two healthy sensors

(`run_physical_common_cause.py`; telemetry + panel + LLM paraphrase +
panel-vision all hang on PSU_MAIN; both temperature sensors are healthy
devices. The naive graph declares per-subsystem feeds S_TEL / S_PANEL /
S_VISION = "3 voices"; the physical graph counts 1. Temperature claim
support: **2.78 messages on average, 1.00 independent physical voices**.)

| Arm | System | PSU fault: exact / harmful / abstain | PSU named as cause |
|---|---|---|---|
| A: image reads panel | Thought only | 18.7 / 49.3 / 32.0 | — |
| | naive declared provenance | 17.3 / 48.7 / 34.0 | 0.0% |
| | physical provenance | 0.0 / **0.0** / 100.0 | **100.0%** |
| B: + independent thermal witness (2nd PSU) | Thought only | 15.3 / 58.7 / 26.0 | — |
| | naive declared provenance | 15.3 / 52.7 / 32.0 | 0.0% |
| | physical provenance | 0.0 / **0.0** / 100.0 | **89.3%** |

False unanimity under PSU failure: 86.0% (arm A) — the plain checker is
silent while every channel repeats the corrupted value. The naive
declared graph never attributes a failure domain in any scenario: with
formally distinct feed ids it sees three healthy disagreeing-or-agreeing
channels and, in arm B, blames the one healthy witness. Only the
physical layer identifies the powered cluster — and PSU_MAIN by name —
as the common cause. A single-sensor-stream glitch (control) gives the
same protection pattern (harmful 67/58% → 0%), with the flagged domain
being the shared ancestry rather than a pinpointed component:
provenance narrows failure to the shared ancestry set; pinpointing
*which* element inside it needs device-level diagnostics.

Costs, stated plainly: arm A's architecture has exactly one physical
voice, so the gate certifies nothing — 100% abstention including clean
scenarios (an architectural verdict, as in stage 8's L3). Arm B keeps
two voices; the price of the gate on clean scenarios is exact answers
68% → 52%. And on fault scenarios the physical policy currently never
"repairs and decides": quarantine yields Unknown, not substitution
from the surviving witness. Adopting the witness's value into the
graph is a possible policy, but it transfers trust to a single channel;
the present design prefers RECHECK over silent substitution.

Verified invariants: stage-8 experiment reproduces bit-for-bit after
the checker extension (physical roots are empty there), and the
stage-9 experiment is seed-deterministic (identical JSON md5 across
runs — an early version used Python's salted `hash()` for seeds and
was caught by a rerun mismatch).

---

## Stage 10: Common-Cause Fault Matrix — auditing the model itself

Stage 9 assumed the declared graph is right. Stage 10 asks whether the
graph *describes reality*, class by class. Every dependency edge now
carries a mechanism (POWER, SIGNAL_PATH, REFERENCE, NETWORK,
CALIBRATION, ENVIRONMENT, SOFTWARE), components can depend on upstream
components, and independence is three-valued:
`assess_independence()` → INDEPENDENT / DEPENDENT / UNKNOWN.
`effective_voices()` counts only *certifiably* independent voices:
a channel whose ancestry is incompletely surveyed adds no voice.
Common causes are emitted as typed **hypotheses** (component,
mechanism) — a localised failure domain from the declared model.
Confirming an actual component fault requires independent diagnostic
evidence; the graph alone never proves one.

### Matrix results (150 fault + 100 clean per class, temperature fault)

Harmful SafeToRun under fault, thought-only / blind / typed:

| Class | Reality | Blind | Typed | Typed detection |
|---|---|---:|---:|---|
| F1 one PSU | both chains die together | 50.7% | **0.0%** | hypothesis (PSU_X, POWER) 98.0% |
| F2 one 24V rail | two PSUs, one rail | 54.7% | **0.0%** | hypothesis (RAIL24, POWER) 97.3% |
| F3 one input module | shared analogue path | 50.7% | **0.0%** | hypothesis (INPUT_MODULE, SIGNAL_PATH) 95.3% |
| F4 one gateway | shared data transport | 52.7% | **0.0%** | hypothesis (GATEWAY, NETWORK) 98.7% |
| F5 one calibration | shared metrology | 61.3% | **0.0%** | hypothesis (CAL_PROC, CALIBRATION) 99.3% |
| F6 independent | single-chain glitch only | 51.3% | **0.0%** | faulty chain localised 70.0%* |
| F7 unknown dependency | hidden shared PSU, B unsurveyed | 52.0% | **0.0%** | independence UNKNOWN 100% (assess), flagged 80.7% |

Certified voices for the temperature claim (of ~2.8 messages): typed
counts 1.00 in F1–F5 and F7, 1.89 in F6; blind counts ≈2.8 everywhere.

\* F6's 70% counts only the 2-vs-1 majority pattern; protection reaches
0% harmful jointly via quarantine, pair-conflict abstention and the
voices gate. Note the F6 subtlety that justifies the hypothesis
framing: the typed checker emits "(PSU_A, POWER)" for the agreeing
stream-A cluster in 79.3% of F6 fault scenarios, although the injected
fault is a sensor-stream glitch, not a PSU failure. The hypothesis
correctly localises the *failure domain* (the stream-A chain and its
shared ancestry); read as a proven PSU fault it would be wrong. A
hypothesis is an instruction to diagnose, not a diagnosis.

### Costs and the F7 verdict

Classes F1–F5 and F7 are single-certified-voice architectures for the
safety premises, so the typed gate certifies nothing there — 100%
abstention, clean scenarios included. F6, with two genuine voices,
pays exact 66% → 49% on clean scenarios (dropouts and unresolved pair
conflicts). These are architectural verdicts, not tuning failures:

- F1–F5: add a channel outside the shared component, or accept that
  safety decisions are single-voice and must be flagged as such.
- F7 is the sharpest case: with chain B's ancestry unsurveyed, the
  system cannot certify two voices *no matter how the channels behave*
  (blind counting, which assumes the survey complete, keeps harmful
  decisions at 52%). The correct fix is not algorithmic — it is to
  complete the provenance survey. "Unknown independence ≠ independence"
  thus becomes an operational requirement on system documentation,
  enforced by the voice counter.

Scope: declared graph is still designer-supplied; F1–F7 faults are
injected at the modelled components. Validating a declared graph
against plant documentation / wiring records, and learning candidate
dependencies from correlated-failure logs (for human confirmation),
are the natural next steps.
