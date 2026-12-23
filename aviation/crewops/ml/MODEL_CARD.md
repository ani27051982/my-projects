<!-- Author: Animesh Kumar Dubey -->
# Model card: CrewOps delay forecaster (`delay-gnn`)

Version backtested: `delay-gnn-20261223042506`. Full numbers: [`results/backtest-2013.json`](results/backtest-2013.json).

## What it predicts

For each scheduled departure and each horizon of 2, 4 and 6 hours, the 10th, 50th and 90th percentile of the
**departure delay in minutes** (negative means early), using only what was known at
T = scheduled departure − horizon. The forecasts feed the risk engine through `delay.forecast.v1`.

## Data

- **Flights:** nycflights13 (CC0): the BTS on-time records of every 2013 departure from EWR, JFK and LGA, with
  tail numbers. After dropping cancelled flights and rows without a tail number or delay: 320,859 legs,
  4,037 tails, 365 days. Loaded by `crewops.data.nyc.load_legs()`, times converted to UTC.
- **Weather:** the hourly airport observations that ship with nycflights13 (EWR, JFK, LGA). A few impossible
  wind readings (over 900 knots) are capped at 100 knots.
- No crew, airline-internal or personal data is used.

## Split (by service month, never shuffled)

| Part | Months (2013) | Leg × horizon rows | Legs | Used for |
| --- | --- | --- | --- | --- |
| Train | Jan–Aug | 640,167 | 213,389 | Fitting all three models and the feature scaling |
| Validate | Sep | 79,833 | 26,611 | Early stopping and the Ray Tune search |
| Calibrate | Oct | 84,510 | 28,170 | Split conformal adjustment, per horizon and per model |
| Test | Nov–Dec | 158,067 | 52,689 | The backtest below; never used for any choice |

Features for later months may use earlier months' actual times as history (for example the previous leg of the
same tail), which is what a live system would also know; labels from later months are never used in training.

## Features (all known at T)

- **Previous leg of the same tail:** its departure delay if it had departed by T, its arrival delay if it had
  landed by T (each with a known/unknown flag), a lower bound on its delay if it was overdue at T, the scheduled
  turn gap and the turn slack. Because only NYC departures exist, the inbound leg is almost never in the data:
  the slack then assumes a hidden return leg as long as the outbound's scheduled block plus two 40-minute turns.
- **Propagation estimate:** max(0, best-known previous arrival delay − turn slack).
- **Origin airport at T:** mean departure delay and count of legs that actually departed in the hour before T,
  and the backlog (legs scheduled by T that had not left).
- **Weather:** the latest observation at or before T: wind, gust, visibility, precipitation, temperature, its age,
  and a missing/stale flag (older than 3 hours).
- **Schedule and calendar:** scheduled block time, departures scheduled within ±30 minutes, local hour, weekday
  and month (raw and cyclic), the horizon, carrier one-hot and origin one-hot.

A property-based test scrambles every actual time and weather report after a random cut-off and checks that no
feature, airport-hour value or graph-model forecast at or before the cut-off changes.

## The models

- **DelayGNN (candidate):** a heterogeneous graph per service day. Leg nodes are (leg, horizon) pairs; airport-hour
  nodes hold the origin's state at the top of the hour containing T, and a GRU reads that airport's previous
  6 hours. Two `HeteroConv` layers of `GATv2Conv` (2 heads, hidden 64, edge features used) run over three edge
  types that all point forward in time: rotation (previous same-tail leg → leg, turn gap), peer (same origin,
  scheduled up to 30 minutes earlier, at most 8), and airport-hour → leg. A shared head outputs non-crossing
  p10/p50/p90 trained with pinball loss; one model covers all horizons (the horizon is a node feature).
- **Propagation baseline:** the propagation estimate above, plus per-horizon quantiles of its training residuals.
- **Gradient-boosting baseline:** three scikit-learn `HistGradientBoostingRegressor` models with quantile loss on
  the same tabular features (no graph), trained on a random 400,000 of the 640,167 training rows.
- **Calibration:** split conformal (conformalised quantile regression) per horizon on October, applied to every
  model, so the coverage comparison is fair.

## Training

CPU only (4 cores). Total wall time 363 s for the `train` command: Ray Tune search about one minute (4 trials, 4 epochs each,
on a random 25% of training days, scored on September), gradient boosting 46 s, graph model 242 s (22 epochs,
early-stopped at the best September epoch 18, AdamW with learning rate halved on plateaus), calibration 2 s.
The graph model used all 243 training days; no subsampling. Chosen settings: hidden 64, learning rate 0.0018,
dropout 0.12. Runs are logged to a local MLflow file store (`ml/mlruns`, git-ignored); weights stay in
`ml/artifacts` (git-ignored).

## Results on the test months (Nov–Dec 2013, after calibration)

Pinball loss is the mean over p10, p50 and p90 in minutes (lower is better); coverage is the share of actual
delays inside p10–p90 (target 80% ± 5).

| Model | Horizon | Pinball loss | MAE of p50 (min) | p10–p90 coverage | Mean width (min) |
| --- | --- | --- | --- | --- | --- |
| **DelayGNN** | all | **5.266** | **14.49** | 79.0% | 38.4 |
| DelayGNN | 2 h | 5.132 | 14.14 | 79.2% | 38.4 |
| DelayGNN | 4 h | 5.264 | 14.49 | 79.0% | 38.4 |
| DelayGNN | 6 h | 5.402 | 14.84 | 78.8% | 38.4 |
| Propagation | all | 6.464 | 16.30 | 80.7% | 56.7 |
| Propagation | 2 h | 6.333 | 15.96 | 80.8% | 55.0 |
| Propagation | 4 h | 6.497 | 16.37 | 80.7% | 57.0 |
| Propagation | 6 h | 6.560 | 16.57 | 80.6% | 58.0 |
| Gradient boosting | all | 5.274 | 14.50 | 79.7% | 42.8 |
| Gradient boosting | 2 h | 5.139 | 14.12 | 79.5% | 41.7 |
| Gradient boosting | 4 h | 5.266 | 14.49 | 79.8% | 43.1 |
| Gradient boosting | 6 h | 5.417 | 14.87 | 79.6% | 43.7 |

**Who won.** The graph model has the lowest pinball loss overall and on every horizon, and the promotion gate
passed (it beats both baselines everywhere and keeps coverage inside 75–85%). It beats the propagation baseline
clearly: −1.20 minutes of pinball loss, 95% interval −1.38 to −1.05 from a paired bootstrap over the 61 test
days. Against gradient boosting the win is too small to be real: −0.008 minutes, 95% interval −0.043 to +0.028,
and gradient boosting is marginally better on p50 error at 2 hours (14.12 vs 14.14) and on the October
calibration month. The graph model's intervals are about 10% narrower at similar coverage. Before calibration
the coverage was 76.6% (graph), 77.5% (boosting) and 83.2% (propagation); conformal adjustment brought all three
near 80%.

## Limits

- **Only NYC departures.** The data has about 1.3 legs per tail per day and never the inbound leg into New York,
  so the rotation edges and the propagation baseline see much less of each aircraft's day than a full network
  would. Most of the signal is tabular (time of day, month, airport backlog, weather), which is why the graph adds
  little over boosting here. The design's full-US BTS data would test the graph structure properly.
- **One year, one region.** 2013 New York weather and schedules; no claim about other airports or years.
- **Weather only at the three origins;** nothing at destinations. NOTAM flags and crew connections are not yet
  features.
- **Cancelled flights are excluded** from training and scoring, so forecasts say nothing about cancellation.
- **Heavy tails:** delays run to 1,300 minutes; pinball loss and p50 error are dominated by the few long delays,
  and the 80% interval says nothing about the worst 10%.
- **Small differences:** the graph-versus-boosting gap is within day-to-day noise; a different seed or month could
  reverse it. Treat the two as equivalent on this data.
- Ray Tune searched only 4 settings on a quarter of the training days for 4 epochs.

## How to reproduce

From `aviation/crewops/services/python` with the project's virtual environment:

```
python -m crewops.ml.cli train --data nyc --tune
python -m crewops.ml.cli backtest --data nyc --out ../../ml/results/backtest-2013.json
python -m crewops.ml.cli gate --results ../../ml/results/backtest-2013.json
```

Seeds are fixed; small run-to-run differences can still come from multi-threaded CPU kernels and Ray scheduling.
