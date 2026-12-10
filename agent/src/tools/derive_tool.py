# -*- coding: utf-8 -*-
"""derive_property_condition -- asks a separate model, with an empty context, whether a quantity
can be derived from the available columns.

It is a tool rather than something the harness does on its own, so that the call appears in
the record as one the model made: the model calls this, reads the expression that comes back,
judges it, and writes its own search.
"""

from __future__ import annotations

from ..domain import derive
from .registry import tool

_SCHEMA = {
    "type": "object",
    "properties": {
        "quantity": {
            "type": "string",
            "description": "The requested condition in the user's own words, including the "
                           "threshold and its unit if the request gave one -- e.g. "
                           "\"a heat capacity per gram above 2.5 J/(g*K)\" or "
                           "\"a molar mass per heavy atom below 14 g/mol\". One quantity per call.",
        },
    },
    "required": ["quantity"],
}

_DESC = (
    "Work out whether a requested quantity that is NOT one of the stored columns can be written "
    "as a formula over them. A separate model, given nothing but the property table and this one "
    "condition, writes the thermodynamic definition, names the column that supplies each symbol "
    "(or marks it MISSING), and ends with one line: either an inequality over the column codes, "
    "or 'IMPOSSIBLE: <the missing quantity>'.\n"
    "Call it when a condition names a quantity that is not a column, before you build the search. "
    "What comes back is ITS reasoning, not an instruction: read it, judge it, and write the search "
    "yourself. It does not see the rest of this conversation, so it knows only the one condition "
    "you pass.\n"
    "Status values this tool can return. 'ok': it reached a FINAL line (see 'formula' and "
    "'impossible'). 'no_final_line': it answered but never produced a FINAL line -- read 'work' "
    "and decide for yourself. 'unavailable': the separate model could not be reached; the quantity "
    "may still be derivable, so work it out yourself rather than dropping the condition."
)


@tool(name="derive_property_condition", description=_DESC, input_schema=_SCHEMA)
def derive_property_condition(quantity: str, seed: int | None = None) -> dict:
    r = derive.ask(quantity, seed=seed)
    fin = r.get("final") or {"kind": "none"}
    out = {
        "status": r.get("status"),
        "quantity": quantity,
        "work": r.get("work", ""),
        "final_line": fin.get("line"),
    }
    if r.get("status") == "unavailable":
        out["reason"] = r.get("reason")
        out["note"] = ("The separate model could not be reached, so nothing was worked out here. "
                       "Do not treat that as 'impossible': derive the formula yourself from the "
                       "property table, or report the requirement as one you could not apply.")
        return out
    if fin.get("kind") == "impossible":
        out["impossible"] = True
        out["missing"] = fin.get("missing")
        out["note"] = ("It judged the quantity unobtainable because that symbol is in no column "
                       "and cannot be derived from them. Take that as settled for exact "
                       "computation: do not work the arithmetic again. It is NOT a verdict on "
                       "proxies -- this model saw only the property table and was asked for an "
                       "exact derivation, never whether some other column is physically tied to "
                       "the requirement. Go on to the proxy rules before you report the "
                       "requirement as one you could not apply.")
        return out
    if fin.get("kind") == "inequality":
        out["impossible"] = False
        out["formula"] = fin.get("expr")
        out["suggested_op"] = fin.get("op")
        out["formula_unit"] = fin.get("unit")
        out["note"] = (
            "'formula' is the left-hand side it derived. To use it, send that formula in "
            "property_filters as 'expr', with the threshold in 'value' and the unit the REQUEST "
            "used in 'unit' -- take the threshold from the request, not from the inequality above, "
            "and do not put a conversion factor in the formula: the harness derives what unit the "
            "raw columns produce and converts your threshold for you. Check the formula against "
            "the property table before you send it; it is a suggestion, not a verdict.")
        return out
    out["note"] = ("No FINAL line came back. Read 'work' and decide for yourself whether the "
                   "quantity can be written over the stored columns.")
    return out
