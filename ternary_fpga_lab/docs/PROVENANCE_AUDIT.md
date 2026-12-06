# Provenance Audit & Reconciliation (Stage 11)

Stages 8–10 assumed the declared Provenance Graph describes the plant.
Stage 11 audits that assumption. It also refines stage 10's UNKNOWN:
the assessment stays three-valued (INDEPENDENT / DEPENDENT / UNKNOWN),
but every UNKNOWN carries a structured reason —
`UNKNOWN_UNSURVEYED` (go survey the wiring), `UNKNOWN_INCOMPLETE`
(find the missing documentation), `UNKNOWN_CONFLICTING` (resolve the
contradiction between schematic and reality). These are different
engineering tasks and must not collapse into one opaque state.

## Workflow (`terc_router/audit.py`, tests `sim/test_provenance_audit.py` 13/13)

1. Load the declared graph; load an independent reference description
   of the real infrastructure (schematics, wiring, network, calibration
   registry) as a second graph.
2. `compare_graphs(declared, reference)` — pure diff, mutates neither
   side. Findings: MISSING_COMPONENT, MISSING_DEPENDENCY,
   EXTRA_DEPENDENCY (phantom or undocumented reality — a human
   decides which), MECHANISM_CONFLICT, UNSURVEYED_SOURCE.
3. Every material finding becomes a `PROPOSED_DEPENDENCY` in a
   `ProvenanceStore`. Nothing is applied at this point.
4. A human approves or rejects. Application bumps the graph version
   and appends to an immutable history (version, change, basis,
   approver, evidence reference).
5. A proposal whose basis is **observed correlation** (channels failed
   together in logs) is born `requires_physical_verification=True`:
   approving it without a physical-evidence reference raises in code.
   Applied, it only *flags* the involved sources CONFLICTING —
   independence goes UNKNOWN_CONFLICTING until re-survey resolves it.
   Correlation proposes; it never proves a dependency into the graph.
6. While a source is CONFLICTING, it certifies nothing; a
   MARK_SURVEYED proposal (after physical re-inspection) restores it.

## End-to-end measurement (`run_provenance_audit.py`)

Planted drift: undocumented 24V rail over both PSUs, missing gateway
edge, input module with wrong mechanism, phantom calibration edge,
one unsurveyed aux source. Rail fault corrupts both chains together.

- **Audit recall: 7/7 planted defects** (5 missing edges, 1 phantom,
  1 mechanism conflict) plus 2 missing-component and 1 unsurveyed
  findings. Correlation-approval block verified in code path.
- Independence of THOUGHT vs IMAGE across the workflow:
  declared **INDEPENDENT** (false confidence) → after the co-failure
  log is verified and flagged **UNKNOWN / UNKNOWN_CONFLICTING** →
  after reconciliation **DEPENDENT**, shared [(RAIL24, POWER),
  (INPUT_MODULE, SIGNAL_PATH)]. THOUGHT vs AUX starts
  UNKNOWN_UNSURVEYED and ends DEPENDENT via the same rail.
- Decisions on identical fault scenarios before/after: harmful
  41.3% → **0.0%**; the rail is named as common-cause hypothesis in
  0.0% → 99.3% of fault scenarios. Graph v1 → **v12**, 11 recorded
  changes (7 audit proposals, 1 correlation flag, 3 re-surveys).
- **The uncomfortable part:** clean-scenario exact decisions fall
  48% → 0%. The reconciled graph reveals that the safety premises in
  fact have only *one* certified physical voice (everything hangs on
  the rail), so the gate certifies nothing. Part of the pre-audit
  system's apparent competence was false confidence bought with a
  wrong graph. Reconciliation did not make the plant worse; it made
  the system's *knowledge of the plant* true — and the correct
  engineering response is architectural (add a channel outside the
  rail) or an explicitly flagged single-voice policy, not re-tuning
  the checker.

## Principle kept intact

The store's guarantees are enforced by the container, not by reviewer
discipline: no approval → no change; no physical evidence → no
correlation-based change; every change versioned and attributable.
Observed correlation can raise a hypothesis and suspend certification;
only documentation or physical inspection can rewrite the model of
the world — which is exactly the stage-5 rule (proposals vs commits)
applied to the provenance layer itself.
