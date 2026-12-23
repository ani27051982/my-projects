"""DelayGNN: GATv2 message passing over rotations, peers and airport-hours, a GRU over each airport's recent
hours, and non-crossing quantile heads trained with pinball loss. One model serves every horizon: the horizon
is an input feature of each leg node."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

from dataclasses import asdict, dataclass

import torch
from torch import nn
from torch.nn import functional as F  # noqa: N812
from torch_geometric.data import HeteroData
from torch_geometric.nn import GATv2Conv, HeteroConv

from crewops.graph.snapshot import INFORMS, PEER, ROTATION

QUANTILES = (0.1, 0.5, 0.9)
SCALE_MIN = 60.0  # the network works in hours; outputs are converted back to minutes


@dataclass
class GNNConfig:
    leg_dim: int
    ah_dim: int
    hidden: int = 64
    heads: int = 2
    layers: int = 2
    dropout: float = 0.1

    def to_dict(self) -> dict:
        return asdict(self)


class DelayGNN(nn.Module):
    def __init__(self, cfg: GNNConfig) -> None:
        super().__init__()
        self.cfg = cfg
        h, heads = cfg.hidden, cfg.heads
        if h % heads:
            raise ValueError("hidden must be divisible by heads")
        self.leg_in = nn.Sequential(nn.Linear(cfg.leg_dim, h), nn.ReLU(), nn.Linear(h, h))
        self.gru = nn.GRU(cfg.ah_dim, h, batch_first=True)
        self.convs = nn.ModuleList()
        self.norms = nn.ModuleList()
        for _ in range(cfg.layers):
            self.convs.append(
                HeteroConv(
                    {
                        ROTATION: GATv2Conv(h, h // heads, heads=heads, edge_dim=1, add_self_loops=False),
                        PEER: GATv2Conv(h, h // heads, heads=heads, edge_dim=1, add_self_loops=False),
                        INFORMS: GATv2Conv((h, h), h // heads, heads=heads, edge_dim=1, add_self_loops=False),
                    },
                    aggr="sum",
                )
            )
            self.norms.append(nn.LayerNorm(h))
        self.head = nn.Sequential(
            nn.Linear(h + cfg.leg_dim, h), nn.ReLU(), nn.Dropout(cfg.dropout), nn.Linear(h, len(QUANTILES))
        )

    def forward(self, data: HeteroData) -> torch.Tensor:
        """[legs, 3] of p10, p50, p90 in minutes; p10 <= p50 <= p90 by construction."""
        x_leg = data["leg"].x
        h_leg = self.leg_in(x_leg)
        seq = data["airport_hour"].x_seq
        if seq.shape[0]:
            _, last = self.gru(seq)
            h_ah = last[-1]
        else:
            h_ah = seq.new_zeros((0, self.cfg.hidden))
        edge_index = {et: data[et].edge_index for et in (ROTATION, PEER, INFORMS)}
        edge_attr = {et: data[et].edge_attr for et in (ROTATION, PEER, INFORMS)}
        for conv, norm in zip(self.convs, self.norms, strict=True):
            out = conv({"leg": h_leg, "airport_hour": h_ah}, edge_index, edge_attr)
            msg = out.get("leg", torch.zeros_like(h_leg))
            h_leg = norm(h_leg + F.dropout(F.relu(msg), p=self.cfg.dropout, training=self.training))
        raw = self.head(torch.cat([h_leg, x_leg], dim=1))
        p50 = raw[:, 1]
        p10 = p50 - F.softplus(raw[:, 0])
        p90 = p50 + F.softplus(raw[:, 2])
        return torch.stack([p10, p50, p90], dim=1) * SCALE_MIN


def pinball_loss(pred: torch.Tensor, y: torch.Tensor, quantiles: tuple[float, ...] = QUANTILES) -> torch.Tensor:
    """Mean pinball (quantile) loss over every row and quantile, in the units of y."""
    q = torch.tensor(quantiles, dtype=pred.dtype, device=pred.device).unsqueeze(0)
    diff = y.unsqueeze(1) - pred
    return torch.maximum(q * diff, (q - 1) * diff).mean()
