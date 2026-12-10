# The runs behind the paper's numbers

Every figure the paper reports comes from a run recorded here. The per-task records are what the runs themselves
wrote, unedited. `SUMMARY.md` and the `ABOUT.md` files are the one exception: they are generated
from those records as a reading aid.

    core-26-benchmark/     the 26 reported requests, run by each of the four configurations
      arm1-sqlquerygen-single/     (i)   one SQL query, generated once
      arm2-sqlquerygen-multi/      (ii)  SQL over several steps
      arm3-toolcallgen-multi/      (iii) tool calls over several steps
      arm4-agent-cot1/             (iv)  the agent
        report-26.json             per-request scores, the source of the paper's table
        submission.jsonl           what that configuration returned, in submission form
        tasks/<request>/           what that configuration did for one request:
                                     meta.json     the answer, the ids it returned, timing
                                     results.csv   the rows it retrieved
                                     reasoning.*   how it got there
                                     devlog.txt    the same, plus the harness's own lines
        ABOUT.md                   what this configuration is and how it was run

    case-studies/          the four open-ended requests
      cs<n>_<name>/
        request.txt                the request as written, one section per turn
        answer_turn<n>.md          the answer
        conditions.csv             each requirement of the request and how it was handled
        reference_set.csv          the reference compounds, and which came back
        reasoning.*, logs/         the trace
        meta.json                  model, settings, timing, recovery figures

## Reading the scores

The reported figure is retrieval F1, computed from the unrounded precision and recall of the ids
a run held against the answer key, and rounded once at display. `core-26-benchmark/SUMMARY.md`
gives the per-request table.
