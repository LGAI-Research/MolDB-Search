# Natural-language search over a molecular database

Code and run records for the paper **"Natural-language screening of a hundred-million-molecule
library across materials applications in minutes."** The paper is under review; the citation,
the DOI and a link to it will be added here once it is published.

It contains the agent described in that paper, the three configurations it is compared against,
and the 26 natural-language requests they were evaluated on.

The problem is ordinary to state and awkward to solve: a chemist asks for molecules in plain
language -- *"self-assembled monolayer molecules with a carbazole unit connected to a phosphonic
acid anchoring group through an alkyl spacer"* -- and a database of 110 million molecules
has no column for any of that. Individual structural features can be precomputed, but a request
like this one turns on **how** the substructures are linked rather than on whether each is
present, and the possible combinations are far too numerous to annotate in advance; they have to
be evaluated on the molecular graph at query time. So the question has to become a query, the
query has to run without scanning the table, and the rows that come back have to be checked
against what was actually asked.

## Contents

| | |
|---|---|
| [**The four configurations**](#the-four-configurations) | the agent and the three systems it is compared against, with the exact configuration each was run under |
| [**What was evaluated**](#what-was-evaluated) | the core-26 benchmark and the four case studies |
| [**The run records**](#the-run-records) | every number in the paper, with the run that produced it |
| [**Quick start**](#quick-start) | one notebook, start to finish |
| [**Data availability**](#data-availability) | which databases are here, which are not, and why |

---

## The four configurations

They are the agent with capabilities removed, rather than a clean ablation: the steps do not take
away exactly one component each. **(iii)** is the agent without its correction loop, on a tool
layer reduced to one-way execution -- [`FORK.md`](reference-systems/toolcall-generation/FORK.md)
lists every reduction. **(ii)** removes the tools altogether: the model writes SQL itself, so the
unit conversion, functional-group resolution and anchor routing the tool layer performs go with
them. **(i)** is (ii) restricted to a single action.

| | configuration | how the LLM reaches the database | actions | correction loop | retrieval F1 |
|---|---|---|---|---|---:|
| **(i)** | SQL generation, single action | writes SQL directly | 1 | no | 0.500 |
| **(ii)** | SQL generation, twelve actions | writes SQL directly | up to 12 | no | 0.770 |
| **(iii)** | Tool-calling, twelve actions | emits tool-call JSON, a harness executes it | up to 12 | no | 0.965 |
| **(iv)** | **This work** | the same tools, inside an agent loop | up to 12 | yes | **1.000** |

Everything else is held fixed: the same backbone LLM (`google/gemma-4-31B-it`), greedy decoding
at temperature 0, the same database and the same requests. The system prompts of (i) and (ii) are
generated from the agent's own property and functional-group catalogues, and (iii) calls the
agent's own prompt builder, so no configuration can pull ahead of another by having a better
hand-written description of the data.

The last column is the mean retrieval F1 over the 26 reported requests. (iv)'s mean is 0.9999
before rounding: one request out of the 26 scores 0.998 and the rest score 1.000.

---

## What was evaluated

Two things, with different purposes: a scored benchmark of single requests, and four open-ended
requests of the kind the agent is meant for.

### The core-26 benchmark

Twenty-six natural-language requests, one per capability type, across properties (A), structure
(B), identifier and name lookup (C), and combinations of those (D).
[`questions-core-26/questions.json`](questions-core-26/questions.json) holds them as data and
[`questions-core-26/design.md`](questions-core-26/design.md) explains what each one tests and why
it is worded that way.

Each request has a precomputed answer key, so a run is scored by comparing the molecule ids it
returned against that key -- retrieval F1, the figures in the table above. Scoring needs the
answer key, which is tied to the 10,000-molecule database and is not part of this package
(see [Data availability](#data-availability)).

Mean F1 by capability group, over the requests in that group:

| group | requests | (i) | (ii) | (iii) | (iv) |
|---|---:|---:|---:|---:|---:|
| **A** properties | 4 | 1.000 | 1.000 | 1.000 | 1.000 |
| **B** structure | 11 | 0.452 | 0.606 | 0.918 | 1.000 |
| **C** identifier and name lookup | 8 | 0.475 | 0.958 | 1.000 | 1.000 |
| **D** combined | 3 | 0.077 | 0.560 | 1.000 | 1.000 |
| **all** | **26** | **0.500** | **0.770** | **0.965** | **1.000** |

Writing SQL directly is enough for property filters (A) and breaks down on structure (B) and on
requests that combine capabilities (D). The per-request figures behind this table are in
[`core-26-benchmark/SUMMARY.md`](results-reported-in-the-paper/core-26-benchmark/SUMMARY.md).

### The four case studies

One open-ended request per case, each with a reference set of molecules a domain expert would
expect to see: aqueous amine absorbents for CO2 capture, phase change materials for solar
hot-water storage, low-GWP refrigerant candidates, and diesel blendstocks. Cases 1 and 4 ran for
two turns -- the request as written, then one user correction -- and the paper reports the turn-1
figures.

These are not scored against an answer key. What is recorded instead is how each requirement of
the request was handled and which reference compounds came back.

| case | turn | reference recovery | within ceiling | molecules returned | session |
|---|---|---:|---:|---:|---:|
| 1. Aqueous amine absorbents for CO2 capture | 1 *(reported)* | 14/17 | 14/15 | 43,960 | 167.7 s |
| | 2 *(after the correction)* | 15/17 | 15/15 | 44,026 | 298.5 s |
| 2. Phase change materials for solar hot-water storage | 1 | 11/11 | 11/11 | 62,435 | 195.6 s |
| 3. Low-GWP refrigerant candidates | 1 | 8/14 | 8/8 | 233 | 97.0 s |
| 4. Diesel blendstocks | 1 *(reported)* | 14/18 | 14/16 | 234,649 | 211.4 s |
| | 2 *(after the correction)* | 16/18 | 16/16 | 317,839 | 318.4 s |

**The paper reports the turn-1 rows.** A turn-2 row is the state after the user's correction, not
that turn on its own, and its session time is cumulative over both turns. **Reference recovery**
counts the whole reference set; **within ceiling** counts only those reference compounds that meet
the quantified conditions by their stored values, which is the most any correct search could
return -- the ceiling itself can move between turns, because the correction changes which
conditions apply. Per-compound detail is in each case's `reference_set.csv`, and
[`case-studies/SUMMARY.md`](results-reported-in-the-paper/case-studies/SUMMARY.md) carries the
turn-1 table with each folder named.

They were run against the full database of about 110 million molecules, which is not part
of this package.

---

## The run records

**[`results-reported-in-the-paper/`](results-reported-in-the-paper/) holds the run behind every
number in the paper**: for each of the four configurations, what it returned for each of the 26
requests and the score that follows; for each case study, the request, the answer, the conditions
the search actually carried and which reference compounds came back. The per-task records are
what the runs themselves wrote, unedited.

Those records quote the rows the runs retrieved, so they include the property values those rows
carried. That is what the paper reports and the evidence for it, which is why it is published here
in full.

---

## Quick start

Open [`quickstart.ipynb`](quickstart.ipynb) and run all the cells in order. Nothing else needs
setting up: it starts the database, exercises the tools without a model, starts the LLM itself,
and puts one request through the agent. It leaves the database container and the vLLM server it
started running.

```bash
bash agent/setup_env.sh          # once: the Python environment
jupyter lab quickstart.ipynb     # then run all cells
```

It takes about ten minutes, most of it loading the model weights the first time. Part 1 (the
database and the tools) needs only Docker and the environment above; Part 2 (the agent) needs a
GPU and vLLM, which the notebook starts for you. Without a GPU, Part 1 still runs and Part 2
says so and skips. To use an LLM you already serve elsewhere, point `api_base` in
[`agent/config-iv.yaml`](agent/config-iv.yaml) at it and the notebook will use that instead.

> ### What the results will look like, and why
>
> The database in this package is a **one-row stub**: its single `smiles` is the literal text
> `SMILES`, which is not a structure, and every property is the placeholder `-1`. Nothing can
> be found in it.
>
> So **every search you run returns nothing, and that is the correct result for this database.**
> What it demonstrates is that the machinery works end to end -- conditions compile to SQL, the
> functional-group catalogue resolves, the agent plans and corrects itself, and the harness checks
> the answer against what was actually retrieved.
>
> **The outputs saved in the notebook are from a different run** -- the same cells against the
> 10,000-molecule database the table above came from, which is **not part of this package** (see
> [Data availability](#data-availability)). They are there to show what the machinery produces
> with data behind it; re-running the cells replaces them with this database's empty results,
> which do not reproduce the paper's numbers. To see the agent actually retrieve molecules, attach
> your own database -- the notebook's last section and
> [Running it against your own database](#running-it-against-your-own-database) show how.

---

## Layout

```
agent/                          iv -- the agent (src/, setup_env.sh, config-iv.yaml)
reference-systems/
  sql-generation/               i and ii; they differ only in the step budget
  toolcall-generation/          iii, with its own reduced fork of the tool layer
database/                       schema, build script and the one-row stub
questions-core-26/              the 26 requests and the design behind them
results-reported-in-the-paper/  the run records behind every number in the paper
config/                         agent configuration and a database-connection template
```

`reference-systems/toolcall-generation/reftools/` is a deliberately reduced copy of the agent's
tool layer, not a shared import. Its [`FORK.md`](reference-systems/toolcall-generation/FORK.md)
documents every reduction and why: iii is supposed to have one-way access to the database, and a
tool that volunteers a correction, or quietly repairs a malformed argument, would hand it part of
the correction loop that iv is being credited for.

## Running it against your own database

```bash
cd database
./build.sh stub          # the one-row stub -> localhost:55433
```

The stub holds a single row whose `smiles` column is the literal text `SMILES` and whose every
property is `-1`. It parses as no structure, so structure search returns nothing; that is
expected. It exists so the agent, the tools and the page above can be started and checked end to
end.

To attach your own data, load it into the same schema ([`database/schema.sql`](database/schema.sql))
and point `MOLDB_CONFIG` at a connection file of your own -- copy
[`config/postgresql_connect_config.example.json`](config/postgresql_connect_config.example.json).
The agent discovers the available properties from the `properties` table and its execution budget
from the row count.
[`config/agent_config.yaml`](config/agent_config.yaml) documents every setting it uses.

The database needs PostgreSQL with the RDKit cartridge; `database/docker-compose.yml` pins the
image the reported runs used, by digest.

Create the Python environment with `agent/setup_env.sh`. `requirements.txt` is the package set
of the machine the reported runs were made on, pip-frozen; reproducing a run also needs a matching
GPU and CUDA stack.

---

## Data availability

**The databases are not part of this package.** The agent is written for the production database
of about 110 million molecules, and its prompts, defaults and comments assume that scale
throughout; the benchmark was scored against a 10,000-molecule subset of it, with its own answer
key. Both are annotated with property predictions that belong to the organisation that produced
this work, so neither is published, and the one-row stub ships in their place. The code can
therefore be run end to end here, but the numbers cannot be re-derived from this package alone.
The 10,000-molecule database and its answer key go to reviewers and editors during review, and are
otherwise available from the corresponding author on reasonable request.

Every property value in those databases is a model prediction, not a measurement, and the agent
says so in its answers. The predictions come from a model the organisation behind this work
develops (named in the paper's Competing interests), which is why neither is published.

## Notices

The functional-group classification vendored under `accfg_vendor/` is AccFG, used under the MIT
licence. Its matching and overlap-resolution code is byte-identical to upstream; the only change
is the path it loads its two SMARTS tables from. See the `NOTICE.md` beside each copy. Molecule names are resolved online through NCI
CACTUS and PubChem.
