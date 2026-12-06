# Decision Revalidation (Stage 12): model changes revoke certificates

Stage 11 fixed the model of the plant. Stage 12 asks what happens to
decisions that were certified under the *old* model.

## Two metrics, finally separated

Stage 11's "exact falls 48% → 0%" conflated two different quantities:

- **DECISION_ACCURACY** — of the determinations the system actually
  made (decided values), how many were right;
- **CERTIFICATION_COVERAGE** — of all decisions, how many carried
  sufficient certified independent confirmation.

A system can keep the first and lose the second; stage 11's zero was a
coverage zero, not a reasoning zero. Both are reported separately from
now on.

## Mechanism (`terc_router/revalidation.py`, tests `sim/test_revalidation.py` 9/9)

Each decision is registered in a `DecisionLedger` with the premise
signs it rested on and a fingerprint (basis) of the provenance
ancestry used: channel wiring, source dependency edges, upstream
component edges, survey states. The ledger subscribes to the
`ProvenanceStore` (which now snapshots the graph per version), so
every approved model change — and every rollback — automatically
revalidates all registered decisions:

- certified, but basis changed or voices no longer suffice →
  `CERTIFICATION_INVALIDATED_BY_MODEL_CHANGE`, with the specific
  added/removed basis edges in the reason string;
- invalidated or uncertified, but certifiable under the current
  model → `CERTIFIED` again (re-established; basis noted as updated);
- rollback restores the target version's *content* as a new version:
  history is annotated, never rewritten.

The invalidation says nothing about whether the conclusion was wrong.
It says the grounds for certifying it no longer hold.

Unit tests R1/R2/R3: a single-edge change (S_PANEL→GATEWAY)
invalidates only decisions whose basis intersects it (a decision that
never involved WORD stays certified); adding a shared rail over both
clusters revokes the second decision's certification too; rollback to
v1 restores both, and `explain(D1)` preserves the full path
CERTIFIED → INVALIDATED → (re-certified) → INVALIDATED → CERTIFIED
with graph versions and basis diffs.

## Measured fate of certified decisions (`run_decision_revalidation.py`)

250 decisions registered at the drifted v1 graph; rail-fault world.

| Quantity | v1 (drifted) | v12 (reconciled) |
|---|---:|---:|
| DECISION_ACCURACY (decided determinations) | 53.3% | **53.3%** (unchanged) |
| CERTIFICATION_COVERAGE | 78.0% | **0.0%** |
| Accuracy of the certified subset | 54.3% | — (none certified) |

Of the 195 decisions certified at v1, reconciliation invalidated
**100%**: 64 (32.8%) had wrong determined values — false certifications
now caught — and 131 (67.2%) were right but stale: their conclusions
stand, their certificates do not. Rollback to v1 content restored
100% of the certifications, with the complete transition history
(including the invalidation period) preserved per decision.

Read together: at v1 the system certified 78% of its decisions, yet
the certified subset was barely more accurate than everything it
decided (54.3% vs 53.3%) — certification itself was nearly worthless
because the model underneath it was wrong. After reconciliation the
system determines exactly as well as before and certifies nothing,
which is the truth about that plant: one physical voice cannot
corroborate. Invalidation is deliberately not precision-targeted: it
revokes grounds, not conclusions, and a revoked-but-right decision is
the honest price of keeping certificates meaningful.

## Architectural note

TERC now has two independent control loops with the same discipline:
Evidence Integrity (stage 5: proposals vs commits for facts) and
Model Integrity (stages 11–12: proposals vs commits for the dependency
model, plus certificate revocation when the model moves). A decision
in this architecture is never just an answer; it is an answer, the
model version that certified it, and the auditable path of everything
that ever happened to that certification.
