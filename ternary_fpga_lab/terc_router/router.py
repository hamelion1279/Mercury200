"""
Learned depth routers for TERC-controlled Transformers.

Design follows Router-Tuning (Mixture-of-Depths, EMNLP 2025;
github.com/CASE-Lab-UMD/Router-Tuning-Mixture-of-Depths @ 04ee101):
backbone weights stay frozen, only tiny routers are trained. Each router
here is a single linear projection (Router-Tuning's design) over

    [ pooled hidden state of the sequence | epistemic feature vector ]

and outputs a CONTINUE logit for one inter-group checkpoint. Sequence-level
routing is used (one decision per sequence per checkpoint); token-level
routing is a documented extension, not implemented here.

The epistemic features are what makes this a TERC router rather than a
plain confidence router: they come from the Belnap/FPGA tracker
(`controller.epistemic_features`), never from the LM's own softmax.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

import torch
import torch.nn as nn


class TercDepthRouter(nn.Module):
    """One checkpoint router: pooled-hidden + epistemic features -> gate."""

    def __init__(self, hidden_dim: int, epistemic_dim: int, use_epistemic: bool = True):
        super().__init__()
        self.use_epistemic = use_epistemic
        in_dim = hidden_dim + (epistemic_dim if use_epistemic else 0)
        self.proj = nn.Linear(in_dim, 1)
        nn.init.zeros_(self.proj.bias)
        nn.init.normal_(self.proj.weight, std=0.02)

    def forward(self, pooled_hidden: torch.Tensor, epistemic: Optional[torch.Tensor]) -> torch.Tensor:
        """Returns CONTINUE logits of shape (batch,)."""
        if self.use_epistemic:
            if epistemic is None:
                raise ValueError("epistemic features required (use_epistemic=True)")
            x = torch.cat([pooled_hidden, epistemic.to(pooled_hidden.dtype)], dim=-1)
        else:
            x = pooled_hidden
        return self.proj(x).squeeze(-1)


class TercRouterStack(nn.Module):
    """One TercDepthRouter per inter-group checkpoint."""

    def __init__(self, hidden_dim: int, epistemic_dim: int, num_checkpoints: int, use_epistemic: bool = True):
        super().__init__()
        self.routers = nn.ModuleList(
            [TercDepthRouter(hidden_dim, epistemic_dim, use_epistemic) for _ in range(num_checkpoints)]
        )

    def __len__(self) -> int:
        return len(self.routers)

    def forward(self, idx: int, pooled_hidden: torch.Tensor, epistemic: Optional[torch.Tensor]) -> torch.Tensor:
        return self.routers[idx](pooled_hidden, epistemic)


@dataclass
class RoutingTrace:
    groups_executed: List[int]          # group indices actually run, per sample is uniform here
    layers_executed: int
    exited_after_group: Optional[int]   # group index after which we exited, None = full depth
    repasses: int
    gate_probs: List[float]             # CONTINUE probability at each visited checkpoint


def split_into_groups(num_layers: int, num_groups: int) -> List[List[int]]:
    """Contiguous, near-equal layer groups. Returns layer indices per group."""
    if num_groups < 1 or num_groups > num_layers:
        raise ValueError("num_groups must be 1..num_layers")
    groups: List[List[int]] = []
    base, rem = divmod(num_layers, num_groups)
    start = 0
    for g in range(num_groups):
        size = base + (1 if g < rem else 0)
        groups.append(list(range(start, start + size)))
        start += size
    return groups
