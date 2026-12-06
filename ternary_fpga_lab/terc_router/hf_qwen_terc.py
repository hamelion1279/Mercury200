"""
TERC-controlled wrapper for Hugging Face decoder LMs (Qwen3 family first).

`TercControlledLM` wraps any decoder-only HF model exposing the Qwen3/Llama
layout (`.model.embed_tokens`, `.model.layers`, `.model.norm`,
`.model.rotary_emb`, `.lm_head`) and inserts learned TERC depth routers
between contiguous groups of decoder layers:

    embed -> [group 0] -> router? -> [group 1] -> router? -> ... -> norm -> head
                              | exit (skip remaining groups) is allowed at
                              | every checkpoint; an optional extra pass of
                              | the last group ("repass") serves rechecking.

Backbone weights are NOT modified by this wrapper and can be frozen with
`freeze_backbone()` (Router-Tuning protocol: train only the routers).

Execution notes (honest scope):
  * Sequence-level routing, no KV-cache / generation loop yet. This is a
    research prototype for measuring routing behaviour, not a serving stack.
  * Written against `transformers` 5.26 Qwen3 modelling (mask creation via
    `transformers.masking_utils.create_causal_mask`); other versions may
    need the mask helper adjusted.
  * In this sandbox Hugging Face is unreachable and no Qwen3 weights could
    be downloaded, so structural tests use a randomly initialised tiny
    Qwen3. Loading real weights is the same code path:
        lm = AutoModelForCausalLM.from_pretrained("Qwen/Qwen3-4B")
        wrapped = TercControlledLM(lm, num_groups=6)
"""
from __future__ import annotations

from typing import List, Optional, Sequence

import torch
import torch.nn as nn

from .router import RoutingTrace, TercRouterStack, split_into_groups


class TercControlledLM(nn.Module):
    def __init__(
        self,
        lm: nn.Module,
        num_groups: int = 4,
        epistemic_dim: int = 10,
        use_epistemic: bool = True,
        exit_threshold: float = 0.5,
        min_groups: int = 1,
    ):
        super().__init__()
        if not hasattr(lm, "model") or not hasattr(lm.model, "layers"):
            raise TypeError("expected an HF decoder LM with .model.layers (Qwen3/Llama layout)")
        self.lm = lm
        self.config = lm.config
        self.num_groups = num_groups
        self.groups = split_into_groups(len(lm.model.layers), num_groups)
        self.routers = TercRouterStack(
            hidden_dim=lm.config.hidden_size,
            epistemic_dim=epistemic_dim,
            num_checkpoints=num_groups - 1,
            use_epistemic=use_epistemic,
        )
        self.exit_threshold = exit_threshold
        self.min_groups = min_groups

    # -- training control ---------------------------------------------------
    def freeze_backbone(self) -> int:
        """Freeze all LM weights (Router-Tuning protocol). Returns #frozen."""
        n = 0
        for p in self.lm.parameters():
            p.requires_grad = False
            n += p.numel()
        return n

    def router_parameters(self):
        return self.routers.parameters()

    def count_parameters(self) -> dict:
        total = sum(p.numel() for p in self.parameters())
        routers = sum(p.numel() for p in self.routers.parameters())
        backbone = sum(p.numel() for p in self.lm.parameters())
        return {"total": total, "backbone": backbone, "routers": routers}

    # -- forward --------------------------------------------------------------
    def forward(
        self,
        input_ids: torch.Tensor,
        epistemic: Optional[torch.Tensor] = None,
        force_groups: Optional[int] = None,
        repass_last_group: bool = False,
        attention_mask: Optional[torch.Tensor] = None,
    ) -> tuple[torch.Tensor, RoutingTrace]:
        """
        Args:
            input_ids: (batch, seq)
            epistemic: (batch, epistemic_dim) TERC feature vectors, or None
                       (zeros are substituted when routers expect them).
            force_groups: run exactly this many groups (oracle/baseline mode),
                          bypassing routers.
            repass_last_group: run the final executed group one extra time.
        Returns:
            (logits, RoutingTrace) — batch-uniform routing (sequence-level
            gates are pooled per sequence but the *executed path* is decided
            by the mean gate across the batch in this prototype; per-sample
            execution is future work — see docs).
        """
        from transformers.masking_utils import create_causal_mask

        model = self.lm.model
        device = input_ids.device
        batch, seq = input_ids.shape

        hidden = model.embed_tokens(input_ids)
        position_ids = torch.arange(seq, device=device).unsqueeze(0).expand(batch, -1)
        mask_kwargs = {
            "config": self.config,
            "inputs_embeds": hidden,
            "attention_mask": attention_mask,
            "cache": None,
            "position_ids": position_ids,
        }
        causal_mask = create_causal_mask(**mask_kwargs)
        layer_types = getattr(self.config, "layer_types", None)
        position_embeddings = model.rotary_emb(hidden, position_ids)

        if epistemic is None and self.routers.routers and self.routers.routers[0].use_epistemic:
            epistemic = torch.zeros(batch, self.routers.routers[0].proj.in_features - self.config.hidden_size,
                                    device=device, dtype=hidden.dtype)

        trace = RoutingTrace(groups_executed=[], layers_executed=0, exited_after_group=None,
                             repasses=0, gate_probs=[])
        total_groups = force_groups if force_groups is not None else self.num_groups

        for gi, group in enumerate(self.groups):
            if gi >= total_groups:
                break
            for li in group:
                layer = model.layers[li]
                mask = causal_mask
                if layer_types is not None:
                    # Qwen3 in transformers>=5 uses a mask mapping; the plain
                    # causal mask is correct for full-attention layers.
                    mask = causal_mask
                hidden = layer(
                    hidden,
                    attention_mask=mask,
                    position_ids=position_ids,
                    position_embeddings=position_embeddings,
                    use_cache=False,
                )
                if isinstance(hidden, tuple):  # older transformers return tuples
                    hidden = hidden[0]
                trace.layers_executed += 1
            trace.groups_executed.append(gi)

            # Checkpoint: decide whether deeper groups are worth running.
            is_last_planned = (gi == total_groups - 1)
            if not is_last_planned and force_groups is None and gi + 1 >= self.min_groups:
                pooled = hidden.mean(dim=1)
                with torch.no_grad() if not self.training else torch.enable_grad():
                    logits_gate = self.routers(gi, pooled, epistemic)
                prob = torch.sigmoid(logits_gate).mean().item()
                trace.gate_probs.append(prob)
                if prob < self.exit_threshold:
                    trace.exited_after_group = gi
                    break

        if repass_last_group and trace.groups_executed:
            last_group = self.groups[trace.groups_executed[-1]]
            for li in last_group:
                layer = model.layers[li]
                hidden = layer(
                    hidden,
                    attention_mask=causal_mask,
                    position_ids=position_ids,
                    position_embeddings=position_embeddings,
                    use_cache=False,
                )
                if isinstance(hidden, tuple):
                    hidden = hidden[0]
                trace.layers_executed += 1
            trace.repasses += 1

        hidden = model.norm(hidden)
        logits = self.lm.lm_head(hidden)
        return logits, trace


def build_tiny_qwen3_for_structure_test(seed: int = 0) -> TercControlledLM:
    """Randomly initialised tiny Qwen3 + TERC routers (NO trained weights).

    Used only to verify the architectural integration (grouping, gating,
    repass, frozen-backbone gradients) on the genuine Qwen3 code path.
    Any quality claim requires real pretrained weights — unavailable here.
    """
    from transformers import Qwen3Config, Qwen3ForCausalLM

    torch.manual_seed(seed)
    cfg = Qwen3Config(
        vocab_size=512,
        hidden_size=128,
        intermediate_size=256,
        num_hidden_layers=8,
        num_attention_heads=4,
        num_key_value_heads=2,
        max_position_embeddings=256,
    )
    lm = Qwen3ForCausalLM(cfg)
    return TercControlledLM(lm, num_groups=4, epistemic_dim=10)
