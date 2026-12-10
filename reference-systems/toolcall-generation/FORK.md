# The fork: what was changed, and why

`reftools/` is this configuration's own reduced copy of the agent's tool layer (`src/domain` + `src/tools`).
It is a copy rather than a switch because the agent runs the same code: turning the agent-side
machinery off where it stands would change what the agent measures too.

Apart from the changes listed here the fork is kept identical to the layer it came from, because
a narrow diff is what keeps drift from the original detectable.

The premise behind every item below is the same: **in this configuration the LLM's access to the database
runs one way.** The model emits a call, the harness executes it, and the result goes back as data.
Anything in a result that tells the model what to try next is a channel running the other way, and
anything the harness quietly fixes on the model's behalf is the harness solving the request.

## What this fork changes

1. `tools/registry.py::run_tool` — removes the guidance keys (`notes`, `warnings`, `caveat`,
   `hint`, `candidates`, `did_you_mean`) from every result. It is done at that one chokepoint
   rather than at the roughly 66 sites that produce those keys, because editing each site would
   enlarge the diff against the original until drift detection became meaningless.

2. `domain/search.py` — a path that warned about an unrecognised key or property and then dropped
   it becomes a **hard error**.

3. `domain/search.py` — a path that handed a qualitative op with no `value` back to the model
   becomes a **hard error**. A hand-back is only worth anything to a model that can act on it on a
   later round trip.

4. `domain/search.py` — the strict AccFG post-check (a reclassification that narrows substructure
   matches further) is removed.

   Kept: `group` → SMARTS resolution, `unit` conversion, filters → SQL compilation.

5. `domain/search.py::aggregate_molecules` — **no fallback** when the exact path for a
   functional-group aggregate fails. The original falls back quietly to `sql_aggregate` (the broad
   anchor, over-inclusive) and so reports over a **different population**. Which way it goes depends on how warm the AccFG cache is, so the
   same request answers differently depending on execution order. Under a one-way premise the
   harness does not re-attempt by another route behind the model's back: a call it cannot finish
   ends as a failure.

6. `domain/search.py` — **an unknown functional-group name is a hard error** (four places:
   `structure_filters`, `count_filters`, and `group_a`/`group_b` of `path_filters`). The original
   does two things at once: (1) it assembles a candidate list matched to the model's typo ("Did
   you mean one of: carboxyl, carboxylic_ester, …? Retry with one of these"), and (2) it continues
   the search with that condition **dropped**, reporting `status: ok`.

   (1) is reactive correction advice that configuration (i) never receives — Postgres returns
   `column "x" does not exist` and no alternative names. (2), combined with item 1
   above, becomes the **silent loss of a condition**: the model cannot see the warning, and the
   condition is gone.

   The looser anchor returns far more rows than the group itself has, up to the limit cap with the condition absent altogether, as
   `status: ok`. `count_filters` and `path_filters` behave the same way.

   The fork fails with `ValueError` and offers no suggestion. That is the one-way contract, and it
   is the same class of error that configuration (i) gets from Postgres.

7. `domain/search.py` — **the execution strategy is removed from the code**, because iii is "a
   one-way parser that uses tools". With the progression defined as (i) → (ii) (+ multi-action) → (iii)
   (+ tools) → iv (+ the agentic layer), what iii must not have should not sit in the code at all,
   whether or not it would ever fire. The reason is legibility rather than measurement: someone
   reading this module must not come away thinking this configuration has a harness behind it.

   Deleted:

   | deleted | what it was |
   |---|---|
   | the whole `streaming` path | batch streaming over a server-side cursor; now one `db.run_select` |
   | the whole `scale` path | the scale profile (exhaustive/bounded) and its branches |
   | `_budget_for`, `_never_unbounded` | budgets: target matches, rows scanned, time |
   | `_completeness`, `_search_completeness` | the completeness self-report (`exhaustive`/`stop_reason`/`scanned`/`scope`) |
   | `_structure_is_good_anchor` | the **probe query** testing a substructure anchor's fitness (a database access the model did not ask for) |
   | `_uses_harness_sort` | the approximate top-k path in which the harness ranks whatever the budget collected |
   | `_aggregate_streamed_exact` | the streamed exact path for functional-group aggregation |
   | `_estimate_matched`, `_sample_percent`, `_aggregate_estimated` | asking `EXPLAIN` for the scale first and switching to a sample |
   | `on_page` (and in `tools/search_tool.py`) | the progressive-return channel emitting results batch by batch |

   `POST_FILTER_FETCH` (`CANDIDATE_POOL` in the agent) is not a budget but the number of
   candidate rows fetched so that RDKit can judge the conditions SQL cannot express (counts,
   paths). That job is the semantics of the tool, not an execution strategy.

   Aggregation is one SELECT as well. The population of a functional-group condition is defined by
   the broad anchor, exactly as it would be if configuration (ii) wrote the same request in SQL, and the result
   says so through `exact=False`. Item 5 therefore holds automatically, there being only one branch
   to take.

   The compiled query is shown to the model as it is, rather than the query the streaming path
   would have executed, which makes `LIMIT 100001` explicit; the result set is the same.

## The prompt fork (`reftools/prompt.py`)

`src/agent/prompt.py::build_system_prompt` is called and **only the named blocks** are taken out.
If a target block is no longer present in the original the build fails immediately with
`RuntimeError`, so the fork cannot drift silently into claiming a reduction it no longer makes.

Current hash: `2e465366f7da30a9` (86,194 characters, `cot=False`). For contrast, the agent's
own prompt, which this fork does not alter: `cot=True` `b00b85282a84d26b`, `cot=False`
`f173cc651095c418`.
