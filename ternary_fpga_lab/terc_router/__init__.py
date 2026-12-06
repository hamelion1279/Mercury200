"""TERC router package: Belnap epistemic controller + depth routing for Transformers."""

from .belnap import BelnapSnapshot, BelnapTracker, Rule, TRIT_CONTRADICTION, TRIT_FALSE, TRIT_TRUE, TRIT_UNKNOWN
from .controller import (
    ControlSignal,
    ControllerDecision,
    DepthDirective,
    EPISTEMIC_DIM,
    EPISTEMIC_FEATURE_NAMES,
    EpistemicController,
    epistemic_features,
)
# The depth-router symbols need torch; import them lazily (PEP 562) so
# the symbolic layers (Belnap / evidence / trichannel / provenance /
# audit / revalidation) work in environments without torch installed.
_ROUTER_SYMBOLS = {"RoutingTrace", "TercDepthRouter", "TercRouterStack", "split_into_groups"}


def __getattr__(name: str):
    if name in _ROUTER_SYMBOLS:
        from . import router as _router

        return getattr(_router, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "BelnapSnapshot",
    "BelnapTracker",
    "Rule",
    "TRIT_UNKNOWN",
    "TRIT_TRUE",
    "TRIT_FALSE",
    "TRIT_CONTRADICTION",
    "ControlSignal",
    "ControllerDecision",
    "DepthDirective",
    "EPISTEMIC_DIM",
    "EPISTEMIC_FEATURE_NAMES",
    "EpistemicController",
    "epistemic_features",
    "RoutingTrace",
    "TercDepthRouter",
    "TercRouterStack",
    "split_into_groups",
]

from .evidence import (
    Decision,
    EvidenceProposal,
    EvidenceValidator,
    IngestionPipeline,
    Modality,
    RuleBasedExtractor,
    Source,
)

__all__ += [
    "Decision",
    "EvidenceProposal",
    "EvidenceValidator",
    "IngestionPipeline",
    "Modality",
    "RuleBasedExtractor",
    "Source",
]

from .trichannel import (
    IMAGE,
    THOUGHT,
    WORD,
    ChannelView,
    ConsistencyChecker,
    Discrepancy,
    rebuild_tracker_without,
)

__all__ += [
    "WORD",
    "THOUGHT",
    "IMAGE",
    "ChannelView",
    "ConsistencyChecker",
    "Discrepancy",
    "rebuild_tracker_without",
]

from .provenance import ProvenanceAwareChecker, ProvenanceGraph, ProvenanceVerdict, Source

__all__ += [
    "ProvenanceGraph",
    "ProvenanceAwareChecker",
    "ProvenanceVerdict",
    "Source",
]

from .provenance import DIRECT, INFERENCE, PARAPHRASE, TRANSFORMED, Component

__all__ += ["DIRECT", "TRANSFORMED", "PARAPHRASE", "INFERENCE", "Component"]

from .provenance import (
    CALIBRATION,
    DEPENDENT,
    ENVIRONMENT,
    INDEPENDENT,
    INFORMATION,
    NETWORK,
    POWER,
    REFERENCE,
    SIGNAL_PATH,
    SOFTWARE,
    UNKNOWN,
    IndependenceAssessment,
)

__all__ += [
    "POWER", "SIGNAL_PATH", "REFERENCE", "NETWORK", "CALIBRATION",
    "ENVIRONMENT", "SOFTWARE", "INFORMATION",
    "INDEPENDENT", "DEPENDENT", "UNKNOWN", "IndependenceAssessment",
]

from .audit import (
    AuditFinding,
    AuditReport,
    DependencyProposal,
    ProvenanceStore,
    compare_graphs,
    correlation_proposal,
)

__all__ += [
    "compare_graphs",
    "ProvenanceStore",
    "DependencyProposal",
    "AuditReport",
    "AuditFinding",
    "correlation_proposal",
]

from .revalidation import (
    CERTIFIED,
    INVALIDATED,
    UNCERTIFIED,
    Certificate,
    CertificateRevokedError,
    DecisionLedger,
    DecisionRecord,
    DuplicateDecisionError,
)

__all__ += [
    "DecisionLedger", "DecisionRecord", "CERTIFIED", "UNCERTIFIED", "INVALIDATED",
    "Certificate", "CertificateRevokedError", "DuplicateDecisionError",
]
