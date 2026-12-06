# TERC-Router Architecture: Epistemic Control of Transformer Depth

Stage 3 design + prototype. The idea: do not only filter the LM's final
answer — let the Belnap epistemic state (tracked independently of the LM,
ultimately by the FPGA core) influence **how much computation the model
spends and what it does next**.

> Evidence discipline. Hugging Face is unreachable from this sandbox and no
> Qwen3 weights could be downloaded (GitHub works; HF and Git-LFS payloads
> do not). Therefore:
> * the Qwen3 integration is verified **structurally** on a randomly
>   initialised tiny Qwen3 (real `Qwen3ForCausalLM` code path, untrained);
> * quality/compute behaviour is measured on a small Transformer **trained
>   here** on the synthetic propositional task family of stages 1–2;
> * nothing below is a result "on Qwen3-4B". `Qwen-TERC` is the name of the
>   wrapper design, instantiated as `TercControlledLM`.

## 1. Components (all implemented, `terc_router/` package)

| Component | File | Role |
|---|---|---|
| Belnap tracker (Python reference) | `terc_router/belnap.py` | Knowledge state: rules + facts → fixpoint states/masks. **Cross-validated against the CXXRTL FPGA RTL on 150 random graphs: identical states.** In deployment it is replaced 1:1 by the FPGA driver snapshot (same semantics, SPI protocol v2.0). |
| Epistemic controller | `terc_router/controller.py` | Deterministic policy: snapshot + query → `CONTINUE / ASK_FOR_DATA / REJECT_INFERENCE / ISOLATE_CONFLICT (+RECHECK_SOURCE)`, ask/isolate/recheck node lists, depth directive, repass flag. Also builds the 10-dim epistemic feature vector. |
| Depth routers | `terc_router/router.py` | Router-Tuning-style checkpoint gates: single linear layer over `[pooled hidden ‖ epistemic features]` → CONTINUE logit. Backbone frozen; only routers train. |
| HF wrapper | `terc_router/hf_qwen_terc.py` | `TercControlledLM`: groups a Qwen3/Llama-layout model's layers, inserts routers between groups, supports forced depth (oracle/baseline), router-gated early exit, and a true extra pass of the last group (repass). |
| Trained mini experiment | `experiments/run_terc_router_experiment.py` | Grouped 8-layer classifier (4 groups × 2), Phase A backbone training, Phase B frozen-backbone router training, 6 depth policies compared. |
| Tests | `sim/test_terc_controller.py` | Controller policy, tracker↔RTL cross-validation, Qwen3 structure (grouping/exit/repass/frozen grads). |

Related prior art cloned and inspected for this stage (in `/tmp/refs`, not
vendored): Router-Tuning / Mixture-of-Depths (EMNLP 2025, backbone 100%
frozen, linear routers + STE — our training protocol follows it, except our
prototype trains routers on supervised oracle-depth labels instead of STE);
ReMoE (ReLU routing, Megatron-based — design reference for MoE work, not
runnable here); MoDES (training-free expert skipping, targets 8×H100
multimodal MoE — design reference only).

## 2. Control points and signals

```
tokens ─► embed ─► [Group 0] ─► router0 ─► [Group 1] ─► router1 ─► ... ─► norm ─► head
                      ▲ epistemic features (10-dim, from Belnap/FPGA tracker)
controller: query trit + masks ─► CONTINUE / ASK / REJECT / ISOLATE / RECHECK
                                  + recommended groups + repass flag
```

* Routers run at **sequence level** (pooled hidden state). Token-level
  routing is future work.
* The HF wrapper executes a **batch-uniform** path (mean gate decides for
  the batch) — a prototype simplification, stated in code. Per-sample
  execution needs per-sample layer batching and is future work.
* Hard exits are non-differentiable: routers here are trained with a
  supervised loss (oracle-depth labels on a calibration split). End-to-end
  STE training à la Router-Tuning is the documented next step.
* The controller is **outside the LM's critical path** in v1: it consumes
  the tracker state for the current problem instance and steers depth /
  next actions. FPGA-in-the-loop per-token control would need a latency
  budget analysis (SPI frame ≈ hundreds of µs vs µs-scale layer times) and
  is explicitly not claimed.

## 3. Using it with real Qwen3 weights (when HF/GPU is available)

```python
from transformers import AutoModelForCausalLM
from ternary_fpga_lab.terc_router.hf_qwen_terc import TercControlledLM

lm = AutoModelForCausalLM.from_pretrained("Qwen/Qwen3-0.6B")  # or Qwen3-4B on GPU
model = TercControlledLM(lm, num_groups=6, epistemic_dim=10)
model.freeze_backbone()          # Router-Tuning protocol
# train only model.routers on oracle-depth / task data, then:
logits, trace = model(input_ids, epistemic=epi_features, repass_last_group=decision.repass)
```

Start with Qwen3-0.6B on a free GPU tier (Kaggle/Colab), replicate the
mini-experiment protocol (same policies + ablations), then scale to 4B.

## 4. Measured results (mini Transformer, held-out test n=1200)

Backbone: 276,740 params, full-depth accuracy 82.9%. Routers: 225 params/stack.

| Policy | Accuracy | Avg layers (of 8) | Halluc. on Unknown/⊥ | Notes |
|---|---:|---:|---:|---|
| Full depth | 82.92% | 8.00 | 11.8% | baseline |
| Confidence exit (τ=0.90) | 82.92% | **3.97** | 11.8% | strong baseline: same accuracy, half the layers |
| TERC router (+epi features) | 83.67% | 5.62 | 11.0% | gate↔oracle agreement 76.9% |
| Router, **no epi (ablation)** | **83.92%** | 5.56 | 10.6% | gate↔oracle 76.3% |
| TERC router + repass | 83.67% | 5.62 | 11.0% | 55 repasses fired; no accuracy change (mini-model repass is a pooled proxy — the true layer repass exists only in the HF wrapper and is untested for quality) |
| Oracle depth (by hops) | 83.33% | 6.51 | 11.6% | not an upper bound for a model with aux exit heads |

Per regime (all policies): deducible ≈ 89%, unknown_gap = 100%,
contradiction_trap ≈ 55–58% — the trained classifier still struggles to
*output* ⊥, while the tracker computes it exactly. That asymmetry is the
core argument for the controller: its signals carry a symbolic guarantee
the softmax does not.

### Interpretation (including the negative result)

1. **Depth prediction does not need epistemic features here.** The ablated
   router matches/beats the TERC router; the hidden state already encodes
   task difficulty, and confidence exit is cheaper still. Claiming an
   epistemic advantage for *depth alone* would not survive this ablation.
2. **Where the tracker is irreplaceable** is not in choosing depth but in
   the *control semantics*: `ASK_FOR_DATA` with the exact missing leaf
   premises, `REJECT_INFERENCE`/`ISOLATE_CONFLICT` with node-level
   quarantine, and ⊥ ground truth the classifier only reaches ~57% on.
   Depth routing is the carrier; epistemic control is the payload.
3. Next discriminative experiment (needs real Qwen3): tasks where hidden
   state *cannot* know the epistemic state — e.g. evidence arriving after
   the prompt (sensor updates mid-dialogue), where tracker features change
   while the text does not. There the epi-ablation gap should appear if
   the hypothesis is right.

## 5. Stage 4: same text, changing external state (executed)

`experiments/run_state_change_experiment.py` implements exactly that
discriminative test. Each scenario has one fixed token sequence; four
variants differ only in external tracker updates (A: none, B: decisive
reading, C: conflicting readings, D: sensor declared faulty). The LM
hidden state h is bit-identical within a pair; only the TERC feature
vector e changes. Labels are scenario *intent*; the deterministic
controller is a separate symbolic reference, not the label source.
Held-out test: 300 scenarios × 4 variants (fresh permutations/polarities).

| System | Action acc. | Paired sensitivity | ASK-node F1 | Repass acc. |
|---|---:|---:|---:|---:|
| TERC router (h + e) | **100.0%** | 1.00 | 0.00 (learned head) | 100% |
| Router (h only) | 25.0% (= chance) | 0.00 | 0.00 | 50% |
| TERC router, e shuffled at test | **0.0%** | 1.00 | 0.00 | 50% |
| Symbolic controller (reference) | 100.0% | — | exact ask 100% | — |

Latency (update → fixpoint on variant C): FPGA RTL median 384 clock
cycles (CXXRTL Python call ≈ 170 µs; ≈ 22 µs at the stage-2 *estimated*
Fmax — simulation-derived, not a board measurement). Router decision:
≈ 0.05 ms CPU (batch 1, this machine). Independent aux subsystem trit
preserved in 300/300 scenarios under conflicts.

Interpretation, with the circularity stated plainly: intent labels are
defined by the same tracker state that produces e, so 100% for (h+e) is
the *expected* outcome if the channel works — this experiment does not
show the router "discovering" epistemics. What it proves is the
architectural separation itself: (i) the information needed for the
correct action is present in e and absent from h (h-only is at chance,
and its sensitivity is exactly 0); (ii) the trained router actually
*uses* e causally — shuffling e across variants collapses accuracy to
0% (it systematically follows the wrong state), ruling out "extra
parameters" explanations; (iii) one part should NOT be learned: the
exact ASK node list is unrecoverable from a pooled vector (learned head
F1 = 0) while the symbolic controller emits it exactly — keep node-level
outputs symbolic, keep action/depth selection learned.

Architecture rule confirmed by both stages: two independent channels,
h_t = Transformer(x) and e_t = TERC(G_t), fused only inside the router
r_t = Router(h_t, e_t). The TERC graph never depends on LM confidence.

Still open: repeating this on a real Qwen3 (0.6B/4B) where h comes from
pretrained weights, evidence updates arrive mid-dialogue in natural
language, and the LM itself must propose the rule/fact updates that feed
the tracker (the parsing step assumed given throughout this repo).
