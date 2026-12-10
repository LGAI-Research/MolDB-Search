# Case study 2 -- Phase change materials for solar hot-water storage

| | |
|---|---|
| reported in | Supplementary Note 9 |
| run finished | 2026-11-15 13:15:31 |
| system prompt sha256[:16] | `b00b85282a84d26b` (92,312 characters) |
| protocol | one turn: the request as written, no follow-up |
| reference recovery (turn 1) | 11/11 |
| within-ceiling recovery (turn 1) | 11/11 |
| molecules returned by the final search of turn 1 | 62,435 |
| session time (turn 1) | 195.6 s |

Files, in the order they are worth reading:

- `request.txt` -- what was asked, exactly as submitted.
- `answer.md` -- the agent's final answer, verbatim.
- `reasoning.txt` -- the trace to read: the model's plan, what it called and why, what the harness did with each result, and the grounding check.
- `reasoning.json` -- the same trace as data, one object per step. The tool inputs are the `tool_use` steps' `tool_input`.
- `conditions.csv` -- the labelled requirements of the request and how each was handled in turn 1.
- `reference_set.csv` -- the reference compounds (set R), whether each is in the ceiling set C (meets the quantified conditions by its stored values) and whether the search returned it.
- `meta.json` -- model, agent settings, timing, the system-prompt identifier and the SHA-256 of the agent source that ran, and the recovery figures.
- `logs/devlog.txt`, `logs/history.txt` -- the run's own raw logs, kept for anyone checking the trace against what the model was actually sent. `history.txt` is the conversation; `devlog.txt` is the same plus the harness's own lines. Neither repeats the system prompt.

Nothing here is a copy of anything else: where the run wrote the same content under several names, one copy is kept.

The case studies were run with `chat.harness_extra = {"max_results": 1000000}` on each request; the `search.max_results : 100000` in the header of `logs/devlog.txt` is the configuration-file default, which this per-request value overrides.

The case studies were run against the full annotated database of about 110 million molecules, which belongs to the organisation that produced this work and is not part of this release. Only what identifies the engine is recorded here.

The record quotes the rows the run retrieved, with the property values the request asked about. The database itself is not part of this release.
