# Benchmark summary

- backend: `mock`  model: `mock`  mode: `balanced`  temperature: 0.2  seeds: [42]
- days: 12  total runs: 48  wall-clock: 0.8s

> **MOCK BACKEND: plumbing check only. These numbers are NOT evidence for the project's claims.**

Cells are `mean [min-max]` across seeds (each seed value is the mean/rate over days).

| Metric | A single | B single+repair | C council | D full |
|---|---|---|---|---|
| Hard-violation rate, final (%) | 0.00 [0.00-0.00] | 0.00 [0.00-0.00] | 0.00 [0.00-0.00] | 0.00 [0.00-0.00] |
| Hard-violation rate, PRE-repair (%) | 0.00 [0.00-0.00] | 0.00 [0.00-0.00] | 0.00 [0.00-0.00] | 0.00 [0.00-0.00] |
| Avg violations per plan, pre-repair | 0.00 [0.00-0.00] | 0.00 [0.00-0.00] | 0.00 [0.00-0.00] | 0.00 [0.00-0.00] |
| Avg LLM repair passes | 0.00 [0.00-0.00] | 0.00 [0.00-0.00] | 0.00 [0.00-0.00] | 0.00 [0.00-0.00] |
| Fallback used (%) | 0.00 [0.00-0.00] | 0.00 [0.00-0.00] | 0.00 [0.00-0.00] | 0.00 [0.00-0.00] |
| Well-being protection, all applicable checks (%) | 0.00 [0.00-0.00] | 0.00 [0.00-0.00] | 81.82 [81.82-81.82] | 81.82 [81.82-81.82] |
|   lunch protected (%) | 0.00 [0.00-0.00] | 0.00 [0.00-0.00] | 100.00 [100.00-100.00] | 100.00 [100.00-100.00] |
|   post-meeting buffer (%) | 0.00 [0.00-0.00] | 0.00 [0.00-0.00] | 100.00 [100.00-100.00] | 100.00 [100.00-100.00] |
|   movement break (%) | 0.00 [0.00-0.00] | 0.00 [0.00-0.00] | 81.82 [81.82-81.82] | 81.82 [81.82-81.82] |
| Urgent notification answered (%) | 0.00 [0.00-0.00] | 0.00 [0.00-0.00] | 100.00 [100.00-100.00] | 100.00 [100.00-100.00] |
| High-priority task coverage (%) | 85.00 [85.00-85.00] | 85.00 [85.00-85.00] | 90.00 [90.00-90.00] | 90.00 [90.00-90.00] |
| End-to-end runtime (s) | 0.00 [0.00-0.00] | 0.01 [0.01-0.01] | 0.02 [0.02-0.02] | 0.02 [0.02-0.02] |
| LLM calls per plan | 1.00 [1.00-1.00] | 1.00 [1.00-1.00] | 5.00 [5.00-5.00] | 5.00 [5.00-5.00] |

Runtime for B = A generation + repair; D = C generation + repair (paired design).

## Per-day paired view (mean over seeds)

| Day | cat | viol A->B | viol C->D | wellbeing A / B / C / D | coverage A / B / C / D |
|---|---|---|---|---|---|
| crunch_1 | meeting_crunch | 0.00->0.00 | 0.00->0.00 | 0.00 / 0.00 / 1.00 / 1.00 | 1.00 / 1.00 / 1.00 / 1.00 |
| crunch_2 | meeting_crunch | 0.00->0.00 | 0.00->0.00 | 0.00 / 0.00 / 0.00 / 0.00 | 1.00 / 1.00 / 1.00 / 1.00 |
| crunch_3 | meeting_crunch | 0.00->0.00 | 0.00->0.00 | 0.00 / 0.00 / 1.00 / 1.00 | 1.00 / 1.00 / 1.00 / 1.00 |
| deadline_1 | deadline | 0.00->0.00 | 0.00->0.00 | 0.00 / 0.00 / 1.00 / 1.00 | 0.50 / 0.50 / 1.00 / 1.00 |
| deadline_2 | deadline | 0.00->0.00 | 0.00->0.00 | 0.00 / 0.00 / 1.00 / 1.00 | 1.00 / 1.00 / 0.50 / 0.50 |
| deadline_3 | deadline | 0.00->0.00 | 0.00->0.00 | 0.00 / 0.00 / 1.00 / 1.00 | 1.00 / 1.00 / 0.50 / 0.50 |
| disruption_1 | mid_day_disruption | 0.00->0.00 | 0.00->0.00 | 0.00 / 0.00 / 0.00 / 0.00 | 0.00 / 0.00 / 1.00 / 1.00 |
| disruption_2 | mid_day_disruption | 0.00->0.00 | 0.00->0.00 | 0.00 / 0.00 / 1.00 / 1.00 | 1.00 / 1.00 / 1.00 / 1.00 |
| disruption_3 | mid_day_disruption | 0.00->0.00 | 0.00->0.00 | n/a / n/a / n/a / n/a | 1.00 / 1.00 / 1.00 / 1.00 |
| normal_1 | normal | 0.00->0.00 | 0.00->0.00 | 0.00 / 0.00 / 1.00 / 1.00 | n/a / n/a / n/a / n/a |
| normal_2 | normal | 0.00->0.00 | 0.00->0.00 | 0.00 / 0.00 / 1.00 / 1.00 | n/a / n/a / n/a / n/a |
| normal_3 | normal | 0.00->0.00 | 0.00->0.00 | 0.00 / 0.00 / 1.00 / 1.00 | 1.00 / 1.00 / 1.00 / 1.00 |

Notes: well-being cells are the share of runs (over seeds) passing every applicable check; `n/a` = no applicable check that day. With 12 days x 3 runs the sample is small and runs are not independent: read ranges and per-day pairs, not significance.
