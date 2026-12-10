# Core results -- the 26 requests reported in the paper

Retrieval (S-axis) F1 per request, for the four configurations. F1 is computed from the
unrounded precision and recall and rounded once, at display.
Rows are selected by id, never by category name.

| | configuration | run | prompt sha256[:16] |
|---|---|---|---|
| **(i)** | SQL generation, single action | `results_sqlquerygen-single_10k_20261115_125737` | `1c19f1f739763627` |
| **(ii)** | SQL generation, twelve actions | `results_sqlquerygen-multi_10k_20261115_125045` | `34168edac3181fc0` |
| **(iii)** | Tool-calling, twelve actions | `results_toolcallgen-multi_10k_20261115_124400` | `2e465366f7da30a9` |
| **(iv)** | This work | `results_agent-cot1_10k_20261115_123403` | `b00b85282a84d26b` |

## F1 by request

| type | id | (i) | (ii) | (iii) | (iv) |
|---|---:|---:|---:|---:|---:|
| A1 | 1 | 1.000 | 1.000 | 1.000 | 1.000 |
| A2 | 187 | 1.000 | 1.000 | 1.000 | 1.000 |
| A3 | 132 | 1.000 | 1.000 | 1.000 | 1.000 |
| A4 | 38 | 1.000 | 1.000 | 1.000 | 1.000 |
| B1 | 17 | 0.486 | 0.486 | 1.000 | 1.000 |
| B2 | 148 | 0.760 | 0.760 | 1.000 | 1.000 |
| B3 | 20 | 0.248 | 0.024 | 1.000 | 0.998 |
| B4 | 47 | 0.725 | 0.725 | 1.000 | 1.000 |
| B5 | 52 | 1.000 | 1.000 | 1.000 | 1.000 |
| B6 | 11 | 1.000 | 1.000 | 1.000 | 1.000 |
| B7 | 72 | 0.474 | 0.783 | 1.000 | 1.000 |
| B8 | 82 | 0.043 | 0.470 | 1.000 | 1.000 |
| B9 | 23 | 0.000 | 0.232 | 1.000 | 1.000 |
| B10 | 27 | 0.095 | 0.550 | 0.095 | 1.000 |
| B11 | 87 | 0.137 | 0.633 | 1.000 | 1.000 |
| C1 | 32 | 1.000 | 1.000 | 1.000 | 1.000 |
| C2 | 34 | 0.000 | 1.000 | 1.000 | 1.000 |
| C3 | 36 | 1.000 | 1.000 | 1.000 | 1.000 |
| C4 | 172 | 0.000 | 1.000 | 1.000 | 1.000 |
| C5 | 77 | 0.000 | 0.667 | 1.000 | 1.000 |
| C6 | 78 | 1.000 | 1.000 | 1.000 | 1.000 |
| C7 | 186 | 0.000 | 1.000 | 1.000 | 1.000 |
| C8 | 67 | 0.800 | 1.000 | 1.000 | 1.000 |
| D1 | 8 | 0.000 | 0.974 | 1.000 | 1.000 |
| D2 | 39 | 0.232 | 0.640 | 1.000 | 1.000 |
| D3 | 143 | 0.000 | 0.068 | 1.000 | 1.000 |
| **mean** | | **0.500** | **0.770** | **0.965** | **1.000** |

Increments: **+0.270** ((i)->(ii)) · **+0.195** ((ii)->(iii)) · **+0.035** ((iii)->(iv))

Each configuration's folder holds `report-26.json` (the scored items) and `tasks/` (the per-request
execution records).
