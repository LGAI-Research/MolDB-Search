# -*- coding: utf-8 -*-
"""Ask a separate model, with an empty context, whether a quantity can be derived.

The task is given its own call, with nothing else in the context, rather than being asked
inside the agent's full system prompt.

The separate model only answers whether the quantity follows from the available columns and,
if so, with what expression. It never sees the search, and the agent decides what to do with
the answer.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

from . import properties

DEFAULT_BASE_URL = "http://127.0.0.1:8001/v1"   # the auxiliary model: a second server,
                                                # same model id, serving only this call.
                                                # Override with SUBLLM_BASE_URL.
DEFAULT_MODEL = "google/gemma-4-31B-it"
DEFAULT_TIMEOUT = 180.0

_TEMPLATE = """Below is a list of quantities available for a compound, with their units.

{table}

A user asks for compounds with {condition}.

Work through this, then answer.

Step 1. Write the thermodynamic definition of the requested quantity.
Step 2. For each symbol in that definition, name the row above that supplies
        it, or write MISSING if no row supplies it and it cannot itself be
        derived from the rows above.
Step 3. If nothing is MISSING, write the condition as an inequality in terms
        of the codes, and verify that both sides have the same unit.

Decision rule: answer IMPOSSIBLE only if Step 2 produced a MISSING symbol.
Needing arithmetic, several rows, a unit conversion, or a temperature
conversion is NOT a reason to answer IMPOSSIBLE. Whether a dedicated row for
the quantity exists is irrelevant. Assume every row is populated for the
compounds in question.

End your reply with exactly one line, and nothing after it:
FINAL: <inequality in terms of the codes> [unit: <the unit of the left-hand side>]
or
FINAL: IMPOSSIBLE: <the missing quantity>

The unit in brackets is what the left-hand side evaluates to in the units of the
table above; write '-' if it is a plain count or dimensionless."""


_STRUCT_ROWS = [
    ("atoms",          "Atom Count (hydrogens included)", "-"),
    ("heavy_atoms",    "Heavy-atom Count (hydrogens excluded)", "-"),
    ("rings",          "Ring Count", "-"),
    ("aromatic_rings", "Aromatic Ring Count", "-"),
    ("heteroatoms",    "Heteroatom Count (neither C nor H)", "-"),
]


def property_table() -> str:
    """Render the property table from this agent's own catalogue, so the two cannot drift apart."""
    rows = [(c, m["name"], m["db_unit"] or "-") for c, m in properties.PROPERTIES.items()]
    rows += _STRUCT_ROWS
    w_c = max(4, max(len(r[0]) for r in rows))
    w_n = max(8, max(len(r[1]) for r in rows))
    w_u = max(4, max(len(r[2]) for r in rows))
    out = [f"| {'code':<{w_c}} | {'property':<{w_n}} | {'unit':<{w_u}} |",
           f"|{'-' * (w_c + 2)}|{'-' * (w_n + 2)}|{'-' * (w_u + 2)}|"]
    out += [f"| {c:<{w_c}} | {n:<{w_n}} | {u:<{w_u}} |" for c, n, u in rows]
    return "\n".join(out)


def render_prompt(condition: str) -> str:
    return _TEMPLATE.format(table=property_table(), condition=(condition or "").strip())


_FINAL = re.compile(r"^[ \t]*FINAL[ \t]*:[ \t]*(.+?)[ \t]*$", re.IGNORECASE | re.MULTILINE)
_CMP = re.compile(r"(>=|<=|==|=|>|<)")
_CMP_OP = {">=": "ge", "<=": "le", ">": "gt", "<": "lt", "=": "eq", "==": "eq"}


def parse_final(reply: str) -> dict:
    """Parse the trailing FINAL line into an inequality, an impossibility, or nothing."""
    hits = _FINAL.findall(reply or "")
    if not hits:
        return {"kind": "none"}
    line = hits[-1].strip().rstrip(".")
    if line.upper().startswith("IMPOSSIBLE"):
        return {"kind": "impossible", "line": line,
                "missing": line.split(":", 1)[1].strip() if ":" in line else ""}
    unit = None
    m_u = re.search(r"\[\s*unit\s*:\s*([^\]]*?)\s*\]\s*$", line, re.IGNORECASE)
    if m_u:
        unit = m_u.group(1).strip()
        if unit in ("-", ""):
            unit = None
        line = line[:m_u.start()].strip()
    parts = _CMP.split(line)
    if len(parts) < 3:
        return {"kind": "inequality", "line": line, "expr": line, "op": None,
                "value": None, "unit": unit}
    lhs, sym, rhs = parts[0].strip(), parts[1], "".join(parts[2:]).strip()
    try:
        value = float(re.sub(r"[^0-9eE+\-.]", "", rhs))
    except ValueError:
        value = None
    return {"kind": "inequality", "line": line, "expr": lhs,
            "op": _CMP_OP.get(sym), "value": value, "unit": unit}


def ask(condition: str, *, base_url: str | None = None, model: str | None = None,
        seed: int | None = None, timeout: float | None = None,
        max_tokens: int = 1024) -> dict:
    """Put the question to the separate model and return its answer unchanged.

Returns the status, the condition asked about, the full reply, the parsed FINAL line, and
which endpoint and model answered. Failure does not raise: the status reports it so the
agent can read the result and decide for itself.
    """
    base = (base_url or os.environ.get("SUBLLM_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
    mdl = model or os.environ.get("SUBLLM_MODEL") or DEFAULT_MODEL
    tmo = timeout if timeout is not None else float(os.environ.get("SUBLLM_TIMEOUT") or DEFAULT_TIMEOUT)
    prompt = render_prompt(condition)
    payload = {"model": mdl, "messages": [{"role": "user", "content": prompt}],
               "max_tokens": max_tokens, "temperature": 0.0}
    if seed is not None:
        payload["seed"] = int(seed)
    req = urllib.request.Request(f"{base}/chat/completions",
                                 data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=tmo) as r:
            data = json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return {"status": "unavailable", "condition": condition, "endpoint": base,
                "model": mdl, "work": "", "final": {"kind": "none"},
                "reason": f"{type(e).__name__}: {str(e)[:200]}"}
    reply = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
    fin = parse_final(reply)
    return {"status": "ok" if fin["kind"] != "none" else "no_final_line",
            "condition": condition, "endpoint": base, "model": mdl,
            "work": reply.strip(), "final": fin}
