# Case study 4 -- Diesel blendstocks

| | |
|---|---|
| reported in | Supplementary Note 11 |
| run finished | 2026-11-15 13:20:55 |
| system prompt sha256[:16] | `b00b85282a84d26b` (92,312 characters) |
| protocol | two turns: the request as written, then one user correction |
| reference recovery (turn 1) | 14/18 |
| within-ceiling recovery (turn 1) | 14/16 |
| molecules returned by the final search of turn 1 | 234,649 |
| session time (turn 1) | 211.4 s |
| reference recovery after turn 2 | 16/18 |
| within-ceiling recovery after turn 2 | 16/16 |
| session time, both turns | 318.4 s |

**Both turns are here.** The paper reports the turn-1 figures.

| | turn 1 | turn 2 |
|---|---|---|
| what was asked | `request.txt`, first section | `request.txt`, second section |
| the answer | `answer_turn1.md` | `answer_turn2.md` (the final answer) |
| the trace | `reasoning.txt` / `.json`, up to the turn-2 banner | the same files, after it |

Files, in the order they are worth reading:

- `request.txt` -- what was asked, exactly as submitted (both turns, each under its own heading).
- `answer_turn1.md`, `answer_turn2.md` -- the agent's answer at the end of each turn, verbatim. **`answer_turn2.md` is the final answer**; the paper reports the turn-1 figures, which come from `answer_turn1.md`.
- `reasoning.txt` -- the trace to read: the model's plan, what it called and why, what the harness did with each result, and the grounding check. A banner marks where turn 2 begins.
- `reasoning.json` -- the same trace as data, one object per step, both turns in order. The tool inputs are the `tool_use` steps' `tool_input`.
- `conditions.csv` -- the labelled requirements of the request and how each was handled in turn 1.
- `reference_set.csv` -- the reference compounds (set R), whether each is in the ceiling set C (meets the quantified conditions by its stored values) and whether the search returned it.
- `meta.json` -- model, agent settings, timing, the system-prompt identifier and the SHA-256 of the agent source that ran, and the recovery figures.
- `logs/devlog.txt`, `logs/history.txt` -- the run's own raw logs, kept for anyone checking the trace against what the model was actually sent. `history.txt` is the conversation; `devlog.txt` is the same plus the harness's own lines. Neither repeats the system prompt.

Nothing here is a copy of anything else: where the run wrote the same content under several names, one copy is kept.

The case studies were run with `chat.harness_extra = {"max_results": 1000000}` on each request; the `search.max_results : 100000` in the header of `logs/devlog.txt` is the configuration-file default, which this per-request value overrides.

The case studies were run against the full annotated database of about 110 million molecules, which belongs to the organisation that produced this work and is not part of this release. Only what identifies the engine is recorded here.

The record quotes the rows the run retrieved, with the property values the request asked about. The database itself is not part of this release.
