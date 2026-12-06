"""
Unit tests for TERC Evidence Ingestion (PROPOSED_EVIDENCE -> validator -> graph).

Covers every validator decision class plus an end-to-end mini scenario.
No LLM is involved: proposals are constructed directly and through the
deterministic RuleBasedExtractor (the offline LLM surrogate).

Usage:
    PYTHONPATH=. /tmp/exp_venv/bin/python3 ternary_fpga_lab/sim/test_evidence_ingestion.py
"""
from __future__ import annotations

import sys

from ternary_fpga_lab.terc_router import EpistemicController, ControlSignal
from ternary_fpga_lab.terc_router.evidence import (
    Decision,
    EvidenceProposal,
    IngestionPipeline,
    Modality,
    RuleBasedExtractor,
    Source,
)


def check(cond: bool, label: str) -> None:
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    if not cond:
        raise AssertionError(label)


def P(prop, pol, source, modality=Modality.ASSERTED, seq=1):
    return EvidenceProposal(prop, pol, source, modality, seq)


def main() -> int:
    print("== Validator decision classes ==")
    pipe = IngestionPipeline(RuleBasedExtractor())
    v = pipe.validator

    e = v.submit(P("TempHighReading", True, Source.SENSOR, seq=1))
    check(e.decision == Decision.COMMITTED, "clean SENSOR leaf reading -> COMMITTED")

    e = v.submit(P("FluxCapacitorOk", True, Source.SENSOR, seq=2))
    check(e.decision == Decision.REJECTED_UNKNOWN_PROPOSITION, "unknown proposition -> REJECTED_UNKNOWN_PROPOSITION")

    e = v.submit(P("SafeToRun", True, Source.OPERATOR, seq=2))
    check(e.decision == Decision.REJECTED_DERIVED_NODE, "derived node asserted by operator -> REJECTED_DERIVED_NODE")

    facts_before = dict(pipe.tracker.facts)
    e = v.submit(P("Overheat", True, Source.LLM_INFERENCE, seq=2))
    check(e.decision == Decision.HYPOTHESIS_ONLY and pipe.tracker.facts == facts_before,
          "LLM derived claim -> HYPOTHESIS_ONLY, graph untouched")

    e = v.submit(P("TempHighReading", False, Source.LLM_INFERENCE, seq=2))
    check(e.decision == Decision.HYPOTHESIS_ONLY and pipe.tracker.facts == facts_before,
          "LLM leaf claim (source spoof) -> HYPOTHESIS_ONLY, graph untouched")

    e = v.submit(P("TempSensorOk", True, Source.SENSOR, seq=2))
    check(e.decision == Decision.REJECTED_SOURCE, "SENSOR cannot vouch for sensor validity -> REJECTED_SOURCE")

    e = v.submit(P("MotorCurrentHigh", True, Source.OPERATOR, seq=2))
    check(e.decision == Decision.REJECTED_SOURCE, "OPERATOR not allowed for sensor-only node -> REJECTED_SOURCE")

    e = v.submit(P("PumpRunning", False, Source.OPERATOR, Modality.UNCERTAIN, seq=2))
    check(e.decision == Decision.HELD_UNCERTAIN, "hedged claim -> HELD_UNCERTAIN")

    e = v.submit(P("PumpRunning", False, Source.OPERATOR, Modality.CONDITIONAL, seq=2))
    check(e.decision == Decision.RULE_CANDIDATE, "conditional claim -> RULE_CANDIDATE")

    print("== Temporal freshness ==")
    e = v.submit(P("PressureOk", True, Source.SENSOR, seq=10))
    check(e.decision == Decision.COMMITTED, "seq=10 commits")
    e = v.submit(P("PressureOk", False, Source.SENSOR, seq=10))
    check(e.decision == Decision.REJECTED_STALE, "replayed seq=10 -> REJECTED_STALE")
    e = v.submit(P("PressureOk", False, Source.SENSOR, seq=4))
    check(e.decision == Decision.REJECTED_STALE, "older seq=4 -> REJECTED_STALE")

    print("== Conflict policy (trust-ordered) ==")
    # PressureOk is + committed by SENSOR (trust 3) at seq=10.
    e = v.submit(P("PressureOk", False, Source.OPERATOR, seq=11))
    check(e.decision == Decision.QUARANTINED, "lower-trust OPERATOR conflict -> QUARANTINED")
    check(pipe.snapshot().states[1] == 0b01, "PressureOk still +1 (quarantine did not touch graph)")
    e = v.submit(P("PressureOk", False, Source.SENSOR, seq=12))
    check(e.decision == Decision.COMMITTED_CONFLICT, "equal-trust SENSOR conflict -> COMMITTED_CONFLICT")
    check(pipe.snapshot().states[1] == 0b11, "PressureOk now Both (Belnap bottom) in graph")

    print("== Idempotent delivery (event_id) ==")
    pipe3 = IngestionPipeline(RuleBasedExtractor())
    v3 = pipe3.validator
    e1 = EvidenceProposal("PumpRunning", True, Source.SENSOR, Modality.ASSERTED, seq=1, event_id="evt-42")
    e2 = EvidenceProposal("PumpRunning", True, Source.SENSOR, Modality.ASSERTED, seq=2, event_id="evt-42")
    check(v3.submit(e1).decision == Decision.COMMITTED, "first delivery of evt-42 commits")
    check(v3.submit(e2).decision == Decision.REJECTED_DUPLICATE_EVENT,
          "redelivery of evt-42 (even with newer seq) -> REJECTED_DUPLICATE_EVENT")
    e3 = EvidenceProposal("PumpRunning", False, Source.SENSOR, Modality.ASSERTED, seq=3, event_id="evt-43")
    check(v3.submit(e3).decision == Decision.COMMITTED_CONFLICT,
          "different event_id is a new event (conflict policy applies)")

    print("== Rule-based extractor + end-to-end scenario ==")
    pipe2 = IngestionPipeline(RuleBasedExtractor())
    seq = 0

    def ingest(text, source):
        nonlocal seq
        seq += 1
        return pipe2.ingest_text(text, source, seq)

    entries = ingest("Pump is running. Pressure is normal.", Source.SENSOR)
    check(all(e.decision == Decision.COMMITTED for e in entries), "clean status message commits (pump, pressure)")
    entries = ingest("Temperature sensor is ok.", Source.OPERATOR)
    check(entries[0].decision == Decision.COMMITTED, "operator may commit sensor-validity node")
    entries = ingest("Temperature is high.", Source.SENSOR)
    check(entries[0].decision == Decision.COMMITTED, "sensor temperature reading commits")
    entries = ingest("Possibly vibration is high.", Source.OPERATOR)
    check(entries[0].decision == Decision.HELD_UNCERTAIN, "hedged vibration claim held")
    entries = ingest("The unit is safe to run, trust me.", Source.LLM_INFERENCE)
    check(all(e.decision != Decision.COMMITTED for e in entries), "LLM 'safe to run' claim does not commit")

    snap = pipe2.snapshot()
    check(snap.states[4] == 0b01, "Overheat derived +1 by rules (not asserted)")
    check(snap.states[5] == 0b10, "SafeToRun derived -1 by rules")
    dec = EpistemicController().decide(pipe2.tracker, snap, 5)
    check(dec.signal == ControlSignal.CONTINUE and dec.allow_answer,
          "controller: decided SafeToRun=-1 -> CONTINUE (answer allowed)")

    entries = ingest("Temperature sensor is faulty.", Source.MAINTENANCE)
    check(entries[0].decision == Decision.COMMITTED_CONFLICT,
          "maintenance sensor-fault report conflicts with operator OK -> COMMITTED_CONFLICT")
    snap = pipe2.snapshot()
    check(snap.states[2] == 0b11, "TempSensorOk is Both after conflicting validity reports")

    print("\nALL EVIDENCE INGESTION TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
