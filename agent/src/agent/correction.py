"""Classify what went wrong in a tool_result and produce a directive for the model.

The split is deliberate: the harness decides deterministically *what* is wrong and *how
many* retries are allowed; the model decides *how* to fix it.

Outcomes:
  ok          nothing wrong, carry on
  needs_fix   the model must correct its input and retry (malformed SMARTS, unknown
              functional group or property, tool error)
  needs_relax the conditions are too strict (no rows) or the query timed out, so they must
              be loosened or narrowed before retrying
  ask_user    the model cannot settle this alone and should ask the user
  report      not automatically fixable, so explain the result and its limits instead

The directive travels inside the tool_result and tells the model what to do next.

When name resolution has failed for good, the directive allows the model either to ask the
user or to give its best candidate **explicitly labelled as unverified**. Stating an
unverified guess as fact is still forbidden; labelling it honestly is not.
"""

from __future__ import annotations

import json

_FIX_MARKERS = ("[invalid SMARTS]", "[unknown functional group]", "[unknown property]",
                "[structure filter]", "[element composition error]",
                "[count condition]", "[count-condition SMARTS error]", "[path condition]",
                "[sort property ignored]", "[ignored]")
_UNSUP_MARKERS = ("[unsupported property]",)
_SIM_UNDERFILLED_MARKERS = ("[similarity underfilled]",)
_SIM_NAME_MARKERS = ("[similarity name]",)
_SIM_NAME_DIRECTIVE = (
    "The name given for the similarity search's reference molecule could not be resolved inline, so the "
    "similarity condition was dropped and the search proceeded without it. Call resolve_molecule_name with that "
    "name directly (retry with an alternate spelling if needed) to get its SMILES, then retry search_molecules "
    "with similarity.smiles instead of similarity.name. If resolve_molecule_name also fails entirely, follow its "
    "own guidance for that case (it may involve an own-knowledge guess, clearly disclosed as unverified).")
_QUALITATIVE_MARKERS = ("[qualitative threshold]",)
_QUALITATIVE_DIRECTIVE = (
    "A qualitative condition (op=\"low\"/\"high\"/\"very_low\"/\"very_high\") could not be turned into a "
    "threshold because this database's property_statistics has no percentile for that property, so the "
    "condition was NOT applied — the search you just got is missing it. Do not answer as if it had been "
    "applied. Either (a) decide a concrete numeric threshold yourself and retry with ge/le plus that value "
    "(get_property_info gives you min/max/median to reason from, and say in your answer which number you "
    "chose and why), or (b) if no defensible number exists, ask the user for one (clarify).")
_CONTRADICTION_MARKERS = ("[contradictory conditions]",)
_CONTRADICTION_DIRECTIVE = (
    "Two of the conditions you sent cannot both hold — see the warning for which. The result you just "
    "received therefore cannot be the answer to the question as asked. Remove or widen the condition that "
    "makes the others impossible and search again (for a class of substances use "
    "build_substructure_query(mode=\"compound_class\") rather than elements_only; for 'any one of A/B/C' "
    "give the alternatives the same or_tag). Do not answer from this result as if the conditions had all "
    "been applied.")
_UNIT_CONV_MARKERS = ("[unit conversion]",)
_UNIT_CONV_DIRECTIVE = (
    "A unit conversion failed for one of the property conditions (unrecognized unit, or a physical-quantity "
    "mismatch such as mixing a temperature unit with a pressure unit). That condition was dropped rather than run "
    "with a wrong/mixed value. Check that the unit is valid and matches the property's physical quantity (see the "
    "property catalog or get_property_info) and try again with a corrected unit.")
_INFRA_MARKERS = (
    "operationalerror", "interfaceerror",
    "connection failed", "could not connect", "could not connect to server",
    "connection refused", "connection reset", "connection is closed",
    "connection timed out", "server closed the connection",
    "password authentication failed", "authentication failed",
    "no password supplied", "could not translate host name",
    "timeout expired",
)
_INFRA_DIRECTIVE = (
    "A temporary system error prevented access to the database (connection/authentication/network failure). "
    "Honestly tell the user, in their language: 'A temporary system error prevented database access. Please try "
    "again shortly.' Do not suggest relaxing conditions or ask back (clarify) as if the user's question were the "
    "problem, do not repeat the search, and do not fabricate results.")


def _is_infra_error(*texts) -> bool:
    blob = " ".join(str(t) for t in texts if t).lower()
    return any(m in blob for m in _INFRA_MARKERS)


def call_key(name: str, tool_input) -> str:
    """Normalised key for a tool call, used to recognise a repeat of a call that already failed."""
    try:
        payload = json.dumps(tool_input, sort_keys=True, ensure_ascii=False, default=str)
    except Exception:
        payload = str(tool_input)
    return f"{name}:{payload}"


def _has(warnings, markers) -> bool:
    return any(any(m in str(w) for m in markers) for w in (warnings or []))


def classify(name: str, tool_input: dict, result: dict) -> dict:
    """Inspect a tool_result and return its outcome, the reasons, and the directive to send back."""
    if isinstance(result, dict) and result.get("error"):
        err = result["error"]
        if _is_infra_error(err):
            return {"outcome": "report", "reasons": [err], "directive": _INFRA_DIRECTIVE}
        return {"outcome": "needs_fix", "reasons": [err],
                "directive": ("The tool call failed. Fix the input and try again. "
                              "If it is unclear what is needed, ask the user back (clarify).")}

    if name != "search_molecules":
        st = result.get("status") if isinstance(result, dict) else None
        if st == "impossible":
            return {"outcome": "report", "reasons": result.get("reasons") or ["impossible"],
                    "directive": ("The conditions are physically/logically impossible or mutually contradictory. "
                                  "Do not retry; honestly explain to the user why it is impossible (reasons) and, if "
                                  "helpful, suggest amending the conditions.")}
        if st == "timeout":
            return {"outcome": "needs_relax", "reasons": ["timeout"],
                    "directive": ("The query timed out. Narrow the conditions to be more selective (so an index is "
                                  "used) and try once more; if it still fails, explain to the user.")}
        if st == "no_matches":
            return {"outcome": "needs_relax", "reasons": ["0 matches"],
                    "directive": ("No molecules match the conditions. The conditions may be too strict, so widen the "
                                  "range or relax a less-important filter and try once more, or ask the user back "
                                  "(clarify) about which condition to relax.")}
        if st == "qualitative_pending":
            return {"outcome": "needs_relax",
                    "reasons": result.get("reasons") or ["qualitative_pending"],
                    "directive": ("A qualitative condition (\"low ...\", \"high ...\") was sent with no number, so "
                              "NOTHING was filtered on it. No threshold is invented for you, and that is deliberate: "
                              "where a qualitative requirement sits in this database's distribution is not a "
                              "physical statement about the material, and a cutoff taken from the distribution "
                              "lands where no established material exists (it also acts as a molecular-weight "
                              "filter on size-correlated properties). YOU decide the number, from what the stated "
                              "use requires - the reasons above give that property's actual range among the "
                              "candidates that satisfy your other conditions, so use it only to check your value "
                              "is not off by orders of magnitude or in the wrong unit. Re-run the search with a "
                              "numeric value, and state the threshold you chose and why in your final answer.")}
        if st == "derived_pending":
            return {"outcome": "report", "reasons": result.get("reasons") or ["derived_pending"],
                    "directive": ("The requested property is a derived property 'computed' from other properties, but the "
                                  "formula to compile it into a filter is not ready yet. Do not re-try; explain to "
                                  "the user what it is derived from (base/formula), and note that for a specific molecule you "
                                  "can still get its value via lookup_molecule (computed per-molecule, just not filterable).")}
        if st in ("db_error", "error", "unsupported"):
            reason = result.get("reason") or st
            if _is_infra_error(reason):
                return {"outcome": "report", "reasons": [reason], "directive": _INFRA_DIRECTIVE}
            if result.get("hint"):
                return {"outcome": "needs_fix", "reasons": [reason],
                        "directive": ("The name was not matched to anything in this DB. Read the 'hint' in "
                                      "the result, fix the name (or confirm it with get_property_info) and "
                                      "try again. If it turns out the property really is not in this DB, "
                                      "say so honestly instead of retrying.")}
            if result.get("alternative"):
                return {"outcome": "report", "reasons": [reason],
                        "directive": ("That property is not stored in this DB, so it cannot be "
                                      "filtered by name. Read the 'alternative' field in the result "
                                      "and judge for yourself whether the quantity can be reached "
                                      "another way; if it cannot, tell the user it is unavailable "
                                      "here. Do not put a different property in its place.")}
            return {"outcome": "report", "reasons": [reason],
                    "directive": ("This request cannot be handled. Tell the user honestly what could "
                                  "not be done.")}
        if st == "not_found":
            if name == "lookup_molecule":
                return {"outcome": "report", "reasons": [result.get("reason") or st],
                        "directive": ("The molecule for that identifier is not in the DB (nonexistent/not listed). "
                                      "Do not make it up; tell the user it is not there.")}
            if name == "transform_molecule":
                return {"outcome": "report", "reasons": [result.get("reason") or st],
                        "directive": ("The input molecule does not have the specified functional group, so it cannot be substituted. "
                                      "State this and confirm which functional group to change.")}
            return {"outcome": "ask_user", "reasons": [result.get("reason") or st],
                    "directive": ("The name could not be resolved via database lookup. If another name or spelling "
                                  "for the same target comes to mind, try resolve_molecule_name once more with it. "
                                  "If that also fails: should you happen to know with reasonable confidence what "
                                  "this substance is (structure/SMILES) from your own knowledge, use that as a "
                                  "working candidate and continue as usual — confirm it exists in the database with "
                                  "lookup_molecule or search_molecules, then answer based on that. In your final "
                                  "answer, you MUST disclose that the identification itself came from your own "
                                  "knowledge (the database name lookup failed), not from a lookup service — do not "
                                  "present it as if resolve_molecule_name had succeeded. If you have no reasonable "
                                  "guess, ask the user back (clarify) for the exact name/structure or an "
                                  "alternative instead.")}
        if st == "unknown":
            return {"outcome": "ask_user", "reasons": [result.get("reason") or st],
                    "directive": ("That name is not in the catalog. Try build_substructure_query with "
                                  "another common chemical name, or ask the user back (clarify).")}
        warnings = result.get("warnings") if isinstance(result, dict) else None
        if _has(warnings, _SIM_NAME_MARKERS):
            return {"outcome": "needs_fix", "reasons": list(warnings or []),
                    "directive": _SIM_NAME_DIRECTIVE}
        if _has(warnings, _CONTRADICTION_MARKERS):
            return {"outcome": "needs_fix", "reasons": list(warnings or []),
                    "directive": _CONTRADICTION_DIRECTIVE}
        if _has(warnings, _QUALITATIVE_MARKERS):
            return {"outcome": "needs_fix", "reasons": list(warnings or []),
                    "directive": _QUALITATIVE_DIRECTIVE}
        if _has(warnings, _UNIT_CONV_MARKERS):
            return {"outcome": "needs_fix", "reasons": list(warnings or []),
                    "directive": _UNIT_CONV_DIRECTIVE}
        if _has(warnings, _FIX_MARKERS):
            return {"outcome": "needs_fix", "reasons": list(warnings or []),
                    "directive": ("Some conditions were not interpreted or were dropped (invalid SMARTS/unknown "
                                  "functional group·property·element, or an unsupported count/path/sort condition or "
                                  "stats name). Check the specific warning text, fix it (build_substructure_query·"
                                  "get_property_info·verify_smarts as appropriate) and try again.")}
        if _has(warnings, _UNSUP_MARKERS):
            return {"outcome": "report", "reasons": list(warnings or []),
                    "directive": ("Some properties are not stored in this DB, so those conditions "
                                  "were dropped from the search. Name them to the user. Whether any "
                                  "of them can be reached as arithmetic over the stored columns is "
                                  "yours to judge - the derived-property examples in your "
                                  "instructions show that form, and a property filter can carry such "
                                  "a formula in 'expr'. Where it cannot, do not substitute a "
                                  "different property for it.")}
        return {"outcome": "ok", "reasons": []}

    # 2) search_molecules
    status = result.get("status")
    warnings = result.get("warnings") or []
    rowcount = result.get("rowcount", 0)

    if status == "qualitative_pending":
        return {"outcome": "needs_relax",
                "reasons": result.get("reasons") or ["qualitative_pending"],
                "directive": ("A qualitative condition (\"low ...\", \"high ...\") was sent with no number, so "
                              "NOTHING was filtered on it. No threshold is invented for you, and that is deliberate: "
                              "where a qualitative requirement sits in this database's distribution is not a "
                              "physical statement about the material, and a cutoff taken from the distribution "
                              "lands where no established material exists (it also acts as a molecular-weight "
                              "filter on size-correlated properties). YOU decide the number, from what the stated "
                              "use requires - the reasons above give that property's actual range among the "
                              "candidates that satisfy your other conditions, so use it only to check your value "
                              "is not off by orders of magnitude or in the wrong unit. Re-run the search with a "
                              "numeric value, and state the threshold you chose and why in your final answer.")}

    if status == "derived_pending":
        return {"outcome": "report", "reasons": result.get("reasons") or ["derived_pending"],
                "directive": ("The requested property is a derived property 'computed' from other properties, but the "
                              "formula to compile it into a search filter is not ready yet. Do not re-search; explain to "
                              "the user what it is derived from (base/formula), and note that for a specific molecule you "
                              "can look up the base properties with lookup_molecule and compute it directly. Do not "
                              "fabricate results.")}

    if status == "impossible":
        return {"outcome": "report", "reasons": result.get("reasons") or ["impossible"],
                "directive": ("The conditions are physically/logically impossible or mutually contradictory. "
                              "Do not retry; honestly explain to the user why it is impossible (reasons) and, if "
                              "helpful, suggest amending the conditions.")}

    if status == "timeout":
        return {"outcome": "needs_relax", "reasons": ["timeout"],
                "directive": ("The query timed out. Narrow the conditions to be more selective (so an index is used) or "
                              "reduce negative/broad conditions and try once more; if it still fails, explain to the user.")}
    if status == "db_error":
        if _is_infra_error(*warnings):
            return {"outcome": "report", "reasons": ["db_error"] + list(warnings),
                    "directive": _INFRA_DIRECTIVE}
        return {"outcome": "report", "reasons": ["db_error"] + list(warnings),
                "directive": "A DB error occurred. Explain the situation to the user (do not fabricate results)."}

    # status == ok
    if _has(warnings, _SIM_NAME_MARKERS):
        return {"outcome": "needs_fix", "reasons": list(warnings), "directive": _SIM_NAME_DIRECTIVE}
    if _has(warnings, _CONTRADICTION_MARKERS):
        return {"outcome": "needs_fix", "reasons": list(warnings), "directive": _CONTRADICTION_DIRECTIVE}
    if _has(warnings, _QUALITATIVE_MARKERS):
        return {"outcome": "needs_fix", "reasons": list(warnings), "directive": _QUALITATIVE_DIRECTIVE}
    if _has(warnings, _UNIT_CONV_MARKERS):
        return {"outcome": "needs_fix", "reasons": list(warnings), "directive": _UNIT_CONV_DIRECTIVE}
    if _has(warnings, _FIX_MARKERS):
        return {"outcome": "needs_fix", "reasons": list(warnings),
                "directive": ("Some conditions were not interpreted or were dropped (invalid SMARTS/unknown "
                              "functional group·property·element, or an unsupported count/path/sort condition or "
                              "stats name). Check the specific warning text, fix it (build_substructure_query·"
                              "get_property_info·verify_smarts as appropriate) and search again.")}
    if rowcount == 0:
        return {"outcome": "needs_relax", "reasons": ["0 results"],
                "directive": ("Zero molecules match the conditions. The conditions may be too strict, so widen the range "
                              "or relax a less-important filter and try once more, or ask the user back (clarify) about "
                              "which condition to relax.")}
    if _has(warnings, _SIM_UNDERFILLED_MARKERS):
        # Severity-tiered directive. A mild shortfall (e.g. 18 of 20) may genuinely be all that
        # exist, so the softer "proceed if enough" wording stays; a severe one (e.g. 1-2 of 20)
        # essentially never means "this is the complete answer" for a top-k request. Both branches
        # only advise -- this architecture has no way to force a retry, see the module docstring.
        requested = tool_input.get("limit") if isinstance(tool_input, dict) else None
        severe = isinstance(requested, (int, float)) and requested > 0 and (rowcount / requested) < 0.3
        lower_it = ("Lower similarity.threshold gradually (e.g. roughly by half each retry) and search again — do "
                    "NOT drop it close to 0: threshold is not just a post-filter, it controls how much of the "
                    "similarity index can be pruned, so a near-0 value stops being a meaningful similarity search "
                    "and can make the query slow or return an arbitrary, non-similarity-ranked sample instead (a "
                    "floor is enforced regardless).")
        if severe:
            directive = (f"The similarity search returned only {rowcount} of the {int(requested)} requested — far "
                         "too few for this to likely be the complete answer to a 'most similar N' question. " +
                         lower_it + " Only report the current count as final if a retry at a meaningfully lower "
                         "threshold still does not surface more.")
        else:
            directive = ("The similarity search returned somewhat fewer molecules than the requested count, "
                         "because similarity.threshold filtered some candidates out. " + lower_it +
                         " If the current count is already enough to answer, proceed with it.")
        return {"outcome": "needs_relax", "reasons": ["similarity threshold underfilled"], "directive": directive}
    if _has(warnings, _UNSUP_MARKERS):
        return {"outcome": "report", "reasons": list(warnings),
                "directive": ("Some properties are not in the DB and were excluded from the search. Disclose this to the user.")}

    # General request-vs-result gap check, not tied to any specific filter mechanism. The
    # similarity case above already covers 0 < rowcount < limit whenever a similarity condition is
    # present, so this only fires for property/structure/count/path-only searches. A `limit` is set
    # only when the user asked for a count, so a rowcount well below it is either a true fact about
    # the database or the result of one of the agent's own conditions narrowing it further than the
    # request did. The harness cannot tell which, so it asks the model to consider the question
    # rather than letting a short count pass as outcome=ok.
    requested = tool_input.get("limit") if isinstance(tool_input, dict) else None
    if isinstance(requested, (int, float)) and requested > 0 and 0 < rowcount < requested:
        return {"outcome": "needs_relax", "reasons": [f"only {rowcount} of the {requested} requested"],
                "directive": (f"You set limit={int(requested)} because the user asked for that many, but only "
                              f"{rowcount} were found in total. Before answering, decide: is {rowcount} genuinely "
                              "all that exist (state the true count honestly), or did one of your own conditions "
                              "(a numeric range tighter than the question needs, an overly specific structural "
                              "reading, a default parameter) narrow the results beyond what was actually asked? "
                              "**If you chose a threshold yourself for a qualitative requirement, that is the first "
                              "thing to re-examine** - you picked it from domain knowledge, not from this database, "
                              "so it may be stricter than this data supports. If "
                              "something can legitimately be relaxed without changing the question's meaning, retry "
                              "with it relaxed; otherwise proceed with the honest count.")}

    return {"outcome": "ok", "reasons": []}


def exhausted_directive() -> str:
    """Directive for the case where the correction budget has run out.

Asking the user is not the only option left: a best answer may still be given provided it is
explicitly labelled as unverified.
    """
    return ("All auto-correction attempts have been used. Do not repeat further failing calls; honestly explain the "
            "results so far and their limits to the user. If the unresolved part is a substance name and you have a "
            "reasonably confident guess from your own knowledge, one more call to lookup_molecule/search_molecules "
            "to confirm that guess in the database is fine (it only costs the budget if it fails) — then answer "
            "based on that, disclosing that the identification itself came from your own knowledge, not a lookup "
            "service. If you have no reasonable guess, ask how to proceed (clarify).")


def empty_output_directive() -> str:
    """Directive for an empty model response, asking it to generate again."""
    return ("The previous response was empty. You MUST output something — if a tool is needed, one "
            '{"tool_use": {"name": "...", "input": {...}}} JSON; otherwise the answer text for the user '
            "in the language of their question (no empty responses).")


def malformed_action_directive() -> str:
    """Directive for a structured action whose JSON could not be parsed, for instance a deeply
nested tool call missing a closing brace. It asks for the action again rather than letting
the broken text be taken for a final answer.
    """
    return ("The previous output intended a tool-call/clarify JSON but could not be parsed due to a format error "
            "(missing brackets, etc.). Output only ONE valid JSON again, with no explanation — e.g. "
            '{"tool_use": {"name": "...", "input": {...}}} or {"clarify": {...}}.')


def empty_tool_input_directive(name: str) -> str:
    """Directive for a tool called with no arguments at all, which points at the envelope.

When the arguments are written directly under the action instead of inside its `input`
object, the call arrives empty. The tool then reports that it received no conditions, and
the model is liable to read that as its conditions being too weak and to invent new ones.
The real cause is the shape of the call, so this directive names the format rather than the
conditions.

This exists only in the agent configuration, since the directive channel itself does.
    """
    return (f"The call to {name} arrived with no arguments at all. Most often this means the "
            f"arguments were written beside \"name\" instead of inside \"input\". Send it as "
            f'{{"tool_use": {{"name": "{name}", "input": {{<your conditions here>}}}}}} - the '
            f"conditions go INSIDE \"input\". If you did mean to call it with no arguments, say "
            f"so in your thought and choose a different action.")


def step_budget_final_directive(n_results: int) -> str:
    """On reaching the tool-call limit, require a final answer from the results already in hand.

A partially narrowed candidate set is answered with rather than discarded.
    """
    return (f"Stop calling tools. You have reached the tool-call limit. "
            f"{'The previous tool results already returned data' if n_results else 'No tool has returned data yet'} "
            f"- write your FINAL ANSWER now in plain prose using ONLY what you already have. "
            f"Do NOT output JSON and do not call another tool. State plainly which parts of the "
            f"request you could not get to, and present whatever candidates you did narrow down: "
            f"a partially narrowed set is still useful to the user, discarding it is not.")


def force_final_answer_directive() -> str:
    """When the correction budget is spent and the model still emits only action JSON, require a
final answer with no further tool calls.

Without it the unparsed action JSON would be taken for the final answer.
    """
    return ("Stop calling tools. The tool-call budget is exhausted and your last output could not be "
            "parsed as an action. Write your FINAL ANSWER now in plain prose, using only what the "
            "previous tool results already gave you. Do NOT output JSON, do not call another tool. "
            "If the results so far are insufficient, say so plainly and explain what is missing.")


def unrecovered_action_message() -> str:
    """Explicit failure marker returned when even the forced final-answer turn produces action JSON,
so a caller can tell a run that ended without an answer from one that completed normally.
    """
    return ("(No answer was produced: the model kept emitting an unparsable tool call after the "
            "correction budget was exhausted. Please retry, or make the question more specific.)")


def duplicate_directive() -> str:
    """Directive returned instead of repeating a call that already failed with the same input."""
    return ("⚠️ A call with the same conditions has already failed. Do not call again with the same conditions; "
            "substantively change the conditions or ask the user back (clarify).")


def cot_directive() -> str:
    """Directive that starts execution after the model has written its up-front plan.

Unlike interleaving a thought with every action, this mode has the model write the whole plan
as text first and then begin, which keeps planning and execution as separate stages.
    """
    return ("Good — that was your upfront plan, recorded. Do not repeat or restate it. Now begin "
            "executing it: output your first action as the single JSON described in the tool-use "
            "rules above ({\"tool_use\": {...}} or {\"clarify\": {...}}). If, having planned it out, "
            "no tool is actually needed for this question, give the final answer now instead.")
