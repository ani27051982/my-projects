# Author: Animesh Kumar Dubey
"""Offline training pipeline: log data, train, evaluate offline, export.

Run from services/route-policy:

    python -m app.train --rows 20000 --out models

Steps:
1. A logging policy (the static cheapest-price rule with 40% random exploration)
   routes simulated payouts and records the probability of each choice.
2. The first 80% of the log (by time) trains the PyTorch network and posterior.
3. The last 20% evaluates the new policy, the static rule and the logging policy
   with IPS, SNIPS and doubly robust estimates; the simulator also gives each
   policy's true value, which a real system never has.
4. The model is exported to models/policy.npz with a JSON report.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from app.catalog import CATALOG_VERSION
from app.features import encode_candidates
from app.model import TrainConfig, train_policy
from app.ope import LoggedBatch, evaluate, promote
from app.simulator import CorridorSimulator, rules_choice

LOGGING_EPSILON = 0.4
MAX_ROUTES = 4


def log_traffic(rows: int, seed: int) -> dict:
    """Route simulated payouts with the logging policy and keep everything OPE needs."""
    sim = CorridorSimulator(seed=seed)
    feats, actions, probs, rewards, success, cost, hours = [], [], [], [], [], [], []
    contexts, candidate_sets = [], []
    rng = np.random.default_rng(seed + 1)
    for _ in range(rows):
        ctx = sim.sample_context()
        routes = sim.candidates(ctx)
        k = len(routes)
        p = np.full(k, LOGGING_EPSILON / k)
        p[rules_choice(ctx, routes)] += 1.0 - LOGGING_EPSILON
        a = int(rng.choice(k, p=p))
        out = sim.outcome(ctx, routes[a])
        x = encode_candidates(ctx, routes)
        feats.append(x)
        actions.append(a)
        probs.append(p)
        rewards.append(out.reward)
        success.append(float(out.success))
        cost.append(out.cost_bps)
        hours.append(out.hours)
        contexts.append(ctx)
        candidate_sets.append(routes)
    return {
        "sim": sim,
        "feats": feats,
        "actions": np.array(actions),
        "probs": probs,
        "rewards": np.array(rewards),
        "success": np.array(success),
        "cost": np.array(cost),
        "hours": np.array(hours),
        "contexts": contexts,
        "candidates": candidate_sets,
    }


def _pad(rows: list[np.ndarray], width: int = MAX_ROUTES) -> np.ndarray:
    out = np.zeros((len(rows), width))
    for i, r in enumerate(rows):
        out[i, : len(r)] = r
    return out


def run(rows: int = 20000, out_dir: Path = Path("models"), seed: int = 7, epochs: int = 30) -> dict:
    log = log_traffic(rows, seed)
    n_train = int(rows * 0.8)
    tr = slice(0, n_train)
    te = slice(n_train, rows)

    chosen_x = np.stack([f[a] for f, a in zip(log["feats"], log["actions"], strict=True)])
    version = f"bandit-{datetime.now(UTC):%Y%m%d%H%M%S}"
    policy, train_report, _ = train_policy(
        chosen_x[tr],
        log["success"][tr],
        log["cost"][tr],
        log["hours"][tr],
        log["rewards"][tr],
        version=version,
        config=TrainConfig(epochs=epochs, seed=seed),
    )

    rng = np.random.default_rng(seed + 2)
    test_feats = log["feats"][te]
    new_probs, rule_probs, q_hat, true_new, true_rules, true_logging, true_best = (
        [],
        [],
        [],
        [],
        [],
        [],
        [],
    )
    sim = log["sim"]
    for x, ctx, routes, lp in zip(
        test_feats, log["contexts"][te], log["candidates"][te], log["probs"][te], strict=True
    ):
        p_new = policy.choice_probabilities(x, rng)
        p_rule = np.zeros(len(routes))
        p_rule[rules_choice(ctx, routes)] = 1.0
        new_probs.append(p_new)
        rule_probs.append(p_rule)
        q_hat.append(policy.predict(x).expected_reward())
        truth = np.array([sim.expected_reward(ctx, r) for r in routes])
        true_new.append(float(p_new @ truth))
        true_rules.append(float(p_rule @ truth))
        true_logging.append(float(lp @ truth))
        true_best.append(float(truth.max()))

    actions = log["actions"][te]
    logged_prob = np.array([p[a] for p, a in zip(log["probs"][te], actions, strict=True)])
    common = {
        "logged_action": actions,
        "logged_prob": logged_prob,
        "reward": log["rewards"][te],
        "q_hat": _pad(q_hat),
    }
    est_new = evaluate(LoggedBatch(target_probs=_pad(new_probs), **common))
    est_rules = evaluate(LoggedBatch(target_probs=_pad(rule_probs), **common))
    live_value = float(log["rewards"][te].mean())  # on-policy value of the logging policy

    report = {
        "version": version,
        "catalog_version": CATALOG_VERSION,
        "rows": rows,
        "train_rows": n_train,
        "test_rows": rows - n_train,
        "trained_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "train": {k: v for k, v in train_report.items() if k != "train_loss"},
        "final_train_loss": round(train_report["train_loss"][-1], 5),
        "offline_estimates": {"candidate": est_new.as_dict(), "static_rule": est_rules.as_dict()},
        "logging_policy_value": round(live_value, 5),
        "simulator_truth": {
            "candidate": round(float(np.mean(true_new)), 5),
            "static_rule": round(float(np.mean(true_rules)), 5),
            "logging_policy": round(float(np.mean(true_logging)), 5),
            "oracle": round(float(np.mean(true_best)), 5),
        },
        "promote": promote(est_new, max(live_value, est_rules.dr)),
    }
    policy.metadata = {"report": report}
    out_dir.mkdir(parents=True, exist_ok=True)
    policy.save(out_dir / "policy.npz")
    (out_dir / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rows", type=int, default=20000)
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--out", type=Path, default=Path("models"))
    args = parser.parse_args(argv)
    report = run(args.rows, args.out, args.seed, args.epochs)
    print(json.dumps(report, indent=2))
    return 0 if report["promote"] else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
