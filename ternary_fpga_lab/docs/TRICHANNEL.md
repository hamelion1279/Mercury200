# TriChannel: Word / Thought / Image consistency (Stage 7)

Three *representations* of one situation — explicitly not a three-valued
logic. Belnap's four-valued evidence state stays inside THOUGHT, where it
belongs; the TriChannel layer compares representations and localises
*which representation, on which proposition,* disagrees.

| Channel | Question it answers | Implementation here |
|---|---|---|
| WORD (Слово) | What is asserted? | Operator text claims (+ a stated safety belief) |
| THOUGHT (Мысль) | What follows? | Belnap rule graph (`terc_router/belnap.py`, FPGA-equivalent) over sensor telemetry |
| IMAGE (Образ) | What does the world look like? | Independent world-model predicates (thermal/shaft/flow-style observations of the actual state) |

Checker (`terc_router/trichannel.py`, tests `sim/test_trichannel.py`):
per node, decided signs (+1/−1; Unknown/Both abstain) are compared.
2-vs-1 → the odd channel is the suspect (`MAJORITY_CONFLICT`); 1-vs-1 →
node localised, channel undetermined (`PAIR_CONFLICT`); a channel that
is itself Both → `SINGLE_CONFLICTED`. A suspect telemetry node can be
quarantined by *rebuilding* the Thought graph without its evidence —
the core tracker stays monotonic; revision is a host operation.

## Measured results (synthetic latent world, 100 scenarios/class)

Localisation of a single injected fault: **node 93.3%, channel 78.3%**.
"False alarms" on the no-injection class: 15% — most are genuine
discrepancies already latent in the world (an unhealthy temperature
sensor makes WORD/THOUGHT (display reading) disagree with IMAGE (actual
thermal state) with no injection at all; flagging that is arguably
correct behaviour, counted conservatively as false alarm).

Final SafeToRun decision (exact / harmful decided-opposite / abstain):

| Fault in | Thought only | Word overrides | TriChannel + quarantine |
|---|---|---|---|
| none | 68 / 0 / 32 | 85 / 9 / 6 | 68 / 0 / 32 |
| WORD | 63 / 0 / 37 | 56 / **43** / 1 | 63 / 0 / 37 |
| THOUGHT (telemetry) | 36 / **21** / 43 | 86 / 12 / 2 | 32 / **2** / 66 |
| IMAGE | 66 / 0 / 34 | 90 / 9 / 1 | 66 / 0 / 34 |
| **Overall** | 58.2 / 5.2 / 36.5 | **79.2** / 18.2 / 2.5 | 57.2 / **0.5** / 42.2 |

## Interpretation

1. **This is a safety/coverage trade, not an accuracy win.** TriChannel
   repair does not beat Thought-only on exact answers (57.2 vs 58.2);
   it converts wrong decided answers into Unknown: harmful decisions
   fall 5.2% → 0.5% overall, and 21% → 2% under telemetry faults, while
   abstention rises to 42%. In diagnostic terms: fewer confident wrong
   "safe/unsafe" statements, more well-targeted "recheck this sensor".
2. **Naive fusion is dangerous.** Letting the operator's stated belief
   override the graph maximises exact answers (79.2%) and maximises
   harmful ones (18.2%; 43% when the operator is the faulty channel).
   Belief must enter as evidence (stage 5), never as an override.
3. **Channels must be genuinely independent to localise.** Localisation
   works because IMAGE observes the actual state through a different
   modality; if all three channels drank from the same sensor, a 2-vs-1
   vote would just amplify the shared fault. Independence of channels
   is a system-design requirement, not a software detail.
4. Exact-match metrics keep penalising justified Unknowns (e.g. an
   actually-unhealthy sensor correctly blocks the Overheat derivation).
   Harmful-decision rate is the metric this layer optimises.

Scope: synthetic world/channels; no real LLM, camera, or plant. The
natural next step is a real second modality (even a simple physics
simulator fed by independent parameters) and human/LLM word channels —
the interfaces (`ChannelView`, checker, quarantine rebuild) do not
change.
