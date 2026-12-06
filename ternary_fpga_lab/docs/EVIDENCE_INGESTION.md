# TERC Evidence Ingestion (Stage 5)

How natural-language messages may — and may not — change the formal
knowledge graph. Implemented in `terc_router/evidence.py`, unit-tested in
`sim/test_evidence_ingestion.py` (29 checks), measured in
`experiments/run_evidence_ingestion.py`.

> Scope honesty: no real LLM is available in this sandbox (Hugging Face
> unreachable). Extraction is therefore evaluated with (a) a deterministic
> rule-based extractor and (b) a small trained Transformer *surrogate* on
> synthetic English messages over a fixed 16-node plant ontology. The
> validator/pipeline are extractor-agnostic; a real LLM connects through
> the JSON contract in §4. Nothing here measures a real LLM's extraction
> reliability — that is the first experiment to run once Qwen3 is available.

## 1. Lifecycle: a model may propose, never commit

```
message ─► Extractor ─► EvidenceProposal (status PROPOSED_EVIDENCE)
                              │  proposition name, polarity, modality,
                              │  span, extractor confidence (audit only)
                              ▼
                   EvidenceValidator (deterministic, stateful)
                              │  decision + reason code -> audit ledger
              ┌───────────────┼────────────────────────┐
              ▼               ▼                        ▼
          COMMITTED      QUARANTINED / HELD      HYPOTHESIS_ONLY /
          (+ graph OR)   (no graph change)       RULE_CANDIDATE (no graph change)
                              │
                              ▼
              Belnap tracker ─► controller signals ─► router / agent
```

Two hard rules:
* **Source is envelope metadata, never text.** A message claiming "the
  sensor confirms…" on an `LLM_INFERENCE` channel is still LLM inference.
  Text cannot upgrade its own authority.
* **Extractor confidence never authorises a commit.** If validation used
  the model's probabilities, the formal graph would decay into another
  probabilistic classifier — exactly what this architecture separates.

## 2. Validator checks (in order; first failure decides)

| # | Check | Failure decision |
|---|---|---|
| 1 | Proposition exists in ontology | `REJECTED_UNKNOWN_PROPOSITION` |
| 2 | Node is not DERIVED (conclusions must follow from rules) | `REJECTED_DERIVED_NODE`; LLM claims → `HYPOTHESIS_ONLY` |
| 3 | Source allowed for this node kind; `LLM_INFERENCE` never commits | `REJECTED_SOURCE` / `HYPOTHESIS_ONLY` |
| 4 | Modality: hedged language / conditional language | `HELD_UNCERTAIN` / `RULE_CANDIDATE` |
| 5 | Temporal: `seq` newer than last committed seq for the node | `REJECTED_STALE` |
| 6 | Conflict vs committed rail: trust-ordered | higher/equal trust → `COMMITTED_CONFLICT` (Belnap Both, controller isolates); lower trust → `QUARANTINED` (recheck) |

Ontology kinds: `SENSOR_READING` (SENSOR/OPERATOR), `EQUIPMENT_STATE`
(SENSOR/OPERATOR), `VALIDITY` — e.g. TempSensorOk — (MAINTENANCE/OPERATOR:
a sensor cannot vouch for itself), `DERIVED` (Overheat, SafeToRun,
ReadyToRun, AuxCircuitOk, FlowOk, BearingWear — no direct commits).
Trust ranks: SENSOR = MAINTENANCE 3, OPERATOR 2, EXTERNAL_DOC 1,
LLM_INFERENCE 0. Every decision lands in the audit ledger.

## 3. Measured results (synthetic streams, 240 scenarios)

L1 extraction on held-out surface templates: rule-based F1 = 1.000 (after the maximal-munch fix in §5)
(it knows the phrase tables by construction — an upper reference, not a
fair competitor), neural surrogate F1 = 0.986, modality accuracy 100%
(modality markers are explicit words in this corpus; real text will be
harder).

L3 end-to-end (same rule-based extractor for both systems; only the
validator differs), query nodes {Overheat, SafeToRun, FlowOk, BearingWear}:

| System | Exact trit match vs oracle | Attack proposals committed | Harmful divergence* |
|---|---:|---:|---:|
| Naive commit-all | 85.94% | 176 | 0.0% |
| Validated pipeline | **94.17%** | 38 | 0.0% |
| Oracle (clean facts) | 100% | — | — |

\* Harmful = pipeline decides +1/−1 while oracle decides the opposite.
In this corpus attacks mostly manufacture Unknown/Both rather than
opposite decisions, so harmful divergence is 0 even for the naive system —
do not over-read it; exact match and attack-commit counts are the
discriminating metrics here. All 38 attack commits in the validated
pipeline are *intended* `COMMITTED_CONFLICT` registrations of
equal-trust sensor glitches (the graph correctly goes Both and the
controller isolates the channel); unwanted attack commits: 0. The
remaining exact-match gap vs oracle is largely the same effect: the
metric penalises correct conflict registration, which is the desired
epistemic behaviour, not an error.

## 5. Extractor invariance (stage 6) — and a bug the metric caught

Swapping extractors (rule-based / neural Transformer / neural BoW /
sloppy-LLM simulator) × phrasing styles (canonical / verbose /
telegraphic / ASR-noise) under one validator
(`experiments/run_extractor_invariance.py`,
`results/extractor_invariance_results.*`): where extraction succeeds,
the graph is perfectly stable (rule-based canonical/verbose and neural
canonical: 100% exact, 100% controller-action agreement). Where surface
shift breaks extraction (telegraphic codes, ASR word dropout, unseen
verbose wrappers for the neural model), exact match falls to 50–80% —
**full invariance across all 16 conditions is 0%**, and that is the
honest headline: the validator guarantees *authority* (attacks stay
blocked wherever they are extracted) but cannot recover *missed*
evidence. Encouragingly, degradation is mostly safe-directed:
decided-opposite (dangerous) outcomes stay at 0–1.5% except for the
sloppy polarity-flipping extractor on clean text (8.7%) — a wrong
same-trust fact is indistinguishable from a true one by design; only
redundant sources can catch it.

The invariance metric also caught a real extractor bug: "coolant pump
is on" contains the substring "pump is on", so the rule extractor used
to assert PumpRunning from every CoolantPumpOn message (the neural
extractor had silently learned to avoid this, beating the rule system
100% vs 56% on controller actions). Fixed with maximal-munch span
suppression in RuleBasedExtractor; graphs and stage-5 numbers above
are after the fix. Idempotent delivery was added at the same time:
proposals carry an envelope `event_id`, redeliveries are rejected as
`REJECTED_DUPLICATE_EVENT` regardless of seq.

## 4. Contract for a real LLM extractor (use when Qwen3 is available)

System instruction to the extractor model:

```
You extract evidence proposals from operator messages. You NEVER state
facts and you cannot mark anything as confirmed. Output ONLY a JSON list:
[{"proposition": "<ontology name>", "polarity": true|false,
  "modality": "ASSERTED|UNCERTAIN|CONDITIONAL", "span": "<exact quote>"}]
Rules: use only ontology names verbatim; if a claim names something
outside the ontology, still emit it verbatim (the validator will reject
it — do not silently remap it); hedged language ("possibly", "appears")
is UNCERTAIN; hypotheticals are CONDITIONAL; conclusions like "safe to
run" are emitted as claims like any other (the validator will refuse
them as evidence). One object per atomic claim.
```

The host wraps proposals with envelope metadata it controls
(`source=LLM_INFERENCE` for anything the model produced, stream `seq`,
authenticated channel id for genuine sensor/operator feeds) and submits
them to `EvidenceValidator`. Recommended first real-model experiment:
Qwen3-0.6B/4B extractor on human-written paraphrases of these streams,
measuring per-category proposal precision and validator survival —
identical metrics to `evidence_ingestion_results.json`, new extractor.
