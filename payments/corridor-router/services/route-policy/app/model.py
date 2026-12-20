# Author: Animesh Kumar Dubey
"""PyTorch training for the neural-linear bandit.

The network predicts three things for a (context, route) pair: chance of
success, total cost in basis points and settlement hours. Its last hidden layer
is the embedding that the Bayesian linear model in app/policy.py uses for
Thompson sampling.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import torch
from torch import nn

from app.policy import NeuralLinearPolicy
from app.rewards import MAX_HOURS


class RouteNet(nn.Module):
    def __init__(self, in_dim: int, hidden: int = 64, embed: int = 32) -> None:
        super().__init__()
        self.l1 = nn.Linear(in_dim, hidden)
        self.l2 = nn.Linear(hidden, embed)
        self.success = nn.Linear(embed, 1)
        self.cost = nn.Linear(embed, 1)
        self.hours = nn.Linear(embed, 1)

    def embed(self, x: torch.Tensor) -> torch.Tensor:
        return torch.relu(self.l2(torch.relu(self.l1(x))))

    def forward(self, x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        z = self.embed(x)
        return self.success(z).squeeze(-1), self.cost(z).squeeze(-1), self.hours(z).squeeze(-1)


@dataclass
class TrainConfig:
    epochs: int = 30
    batch_size: int = 256
    lr: float = 3e-3
    prior_precision: float = 1.0
    hidden: int = 64
    embed: int = 32
    seed: int = 7


def train_policy(
    x: np.ndarray,
    success: np.ndarray,
    cost_bps: np.ndarray,
    hours: np.ndarray,
    rewards: np.ndarray,
    version: str,
    config: TrainConfig | None = None,
) -> tuple[NeuralLinearPolicy, dict, RouteNet]:
    """Fit the three heads, then the Bayesian linear posterior over rewards."""
    cfg = config or TrainConfig()
    torch.manual_seed(cfg.seed)
    net = RouteNet(x.shape[1], cfg.hidden, cfg.embed)
    opt = torch.optim.Adam(net.parameters(), lr=cfg.lr)
    xt = torch.as_tensor(x, dtype=torch.float32)
    st = torch.as_tensor(success, dtype=torch.float32)
    ct = torch.as_tensor(cost_bps / 100.0, dtype=torch.float32)
    ht = torch.as_tensor(np.minimum(hours, MAX_HOURS) / MAX_HOURS, dtype=torch.float32)
    bce = nn.BCEWithLogitsLoss()
    gen = torch.Generator().manual_seed(cfg.seed)
    losses: list[float] = []
    for _ in range(cfg.epochs):
        order = torch.randperm(len(xt), generator=gen)
        epoch_loss = 0.0
        for start in range(0, len(xt), cfg.batch_size):
            idx = order[start : start + cfg.batch_size]
            logit, cost, hrs = net(xt[idx])
            ok = st[idx] > 0.5
            loss = bce(logit, st[idx])
            if ok.any():
                loss = loss + nn.functional.mse_loss(cost[ok], ct[idx][ok])
                loss = loss + nn.functional.mse_loss(nn.functional.softplus(hrs[ok]), ht[idx][ok])
            opt.zero_grad()
            loss.backward()
            opt.step()
            epoch_loss += float(loss.detach()) * len(idx)
        losses.append(epoch_loss / len(xt))

    weights = {
        "w1": net.l1.weight.detach().numpy(),
        "b1": net.l1.bias.detach().numpy(),
        "w2": net.l2.weight.detach().numpy(),
        "b2": net.l2.bias.detach().numpy(),
        "ws": net.success.weight.detach().numpy(),
        "bs": net.success.bias.detach().numpy(),
        "wc": net.cost.weight.detach().numpy(),
        "bc": net.cost.bias.detach().numpy(),
        "wh": net.hours.weight.detach().numpy(),
        "bh": net.hours.bias.detach().numpy(),
    }
    # Bayesian linear posterior over what the heads still get wrong.
    shell = NeuralLinearPolicy(weights, np.zeros(1), np.eye(1), 1.0, version)
    z = shell.embed(x).astype(np.float64)
    residual = rewards - shell.predict(x).expected_reward()
    d = z.shape[1]
    cov = np.linalg.inv(cfg.prior_precision * np.eye(d) + z.T @ z)
    cov = (cov + cov.T) / 2.0
    mean = cov @ (z.T @ residual)
    noise_var = float(max(np.var(residual - z @ mean), 1e-4))
    policy = NeuralLinearPolicy(weights, mean, cov, noise_var, version)
    report = {"train_loss": losses, "noise_var": noise_var, "embedding_dim": d}
    return policy, report, net
