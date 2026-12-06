# Decision Provenance & Replay (Stage 13)

Stage 12 revoked stale certificates. Stage 13 makes the certificate a
first-class immutable object and proves the whole decision journal is
replayable.

## Certificates (`terc_router/revalidation.py`)

A `Certificate` is frozen at issuance: `cert_id`, `decision_id`,
`graph_version`, `policy_version`, `basis_hash`, `premises_hash`,
`issued_at` (logical clock), `revalidated_from`. It is never edited
and never reused:

- model change breaks the grounds → certificate **revoked forever**;
- decision qualifies again → a **new** certificate is issued, chained
  via `revalidated_from`; the old one stays REVOKED;
- `graph_version` pins the model, `policy_version` pins the rules.
  Rollback of the graph restores the *possibility* of
  re-certification, not the old certificate; if the policy changed in
  the meantime, even a graph-identical state does not restore trust —
  re-registration is required (P3);
- the only sanctioned consumption path is
  `require_active_certificate()`, which raises for revoked,
  superseded, uncertified or policy-stale decisions (P6);
- re-delivery of a decision id is rejected
  (`DuplicateDecisionError`) — the stage-5 event-idempotency rule at
  the decision layer (P4).

Tests `sim/test_decision_replay.py` 15/15: replay at the original
graph version reproduces the issued certificate bit-for-bit (P1);
replay at the new version shows revoked grounds while the old version
still replays history (P2); journal export → JSON round trip → restart
recovers statuses, explanations, replay results and certificate
identity exactly (P5); `explain()` is deterministic across independent
runs.

## Metrics, with the split enforced (`run_decision_replay.py`)

DECISION_ACCURACY is computed over **all** registered decisions
(decided determinations), never over the certified subset; the three
metrics plus INVALIDATION_PRECISION (share of revocations whose
grounds are genuinely gone under the current model):

| Metric | v1 (drifted) | v12 (reconciled) |
|---|---:|---:|
| DECISION_ACCURACY (all decisions) | 53.3% | 53.3% |
| CERTIFICATION_COVERAGE | 78.0% | 0.0% |
| CERTIFIED_DECISION_ACCURACY | 54.3% | — |

- Full reconciliation: INVALIDATION_PRECISION **100%** (all 195
  revocations correspond to genuinely collapsed grounds); 64 revoked
  decisions had wrong values, 131 were right but stale.
- Single-edge probe (one S_PANEL→GATEWAY edge): all 195 certificates
  touching that ancestry are revoked, INVALIDATION_PRECISION **0%** —
  every revocation is conservative (basis changed, voices still
  sufficient), and 100% are re-certified (new certificates) on the
  next unrelated change. This is the measured price of strict basis
  versioning: transient, fully-recoverable distrust, never silent
  reuse.
- Policy change alone (graph untouched): 195 active certificates →
  0 usable. Rules are part of the certificate's identity.
- Certificate census over the full cycle: **390 issued, 195 revoked,
  195 active** — every restoration is visible as a new issuance.
- Replay verification: 100% of v1-certified decisions reproduce their
  issued basis hash against the v1 snapshot after all changes;
  journal restart is byte-identical in statuses and explanations.

## What this closes

A TERC decision is now an auditable object: the determined value, the
premises it rested on, the graph version and policy that certified
it, every revocation and its reason, and a replay procedure that
reproduces any historical state of that lifecycle. The architecture
can answer not only "what do you conclude?" but "on what grounds was
this conclusion acceptable, at that time, under that model — and what
happened to those grounds since?"
