"""The tool registry.

Each tool is declared as a name, a description and a JSON Schema for its input. The harness
puts these declarations in front of the model, executes whatever the model asks for through
run_tool, and appends the result to the conversation.
"""

from __future__ import annotations

import inspect

# name -> {"spec": {...}, "fn": callable}
TOOLS: dict[str, dict] = {}


def tool(name: str, description: str, input_schema: dict):
    def decorator(fn):
        TOOLS[name] = {"spec": {"name": name, "description": description,
                                "input_schema": input_schema}, "fn": fn}
        return fn
    return decorator


def tool_specs(names: list[str] | None = None) -> list[dict]:
    names = list(TOOLS) if names is None else names
    return [TOOLS[n]["spec"] for n in names]


def run_tool(name: str, tool_input: dict | None, harness: dict | None = None) -> dict:
    """Execute a tool.

`harness` carries settings that belong to the harness rather than to the model, such as a
random seed. Those are injected only into parameters the tool function actually declares,
and never override a value the model supplied. This is how an argument that is deliberately
absent from the input schema -- so the model cannot set it -- still reaches the tool.
    """
    if name not in TOOLS:
        return {"error": f"unknown tool: {name}", "available": list(TOOLS)}
    fn = TOOLS[name]["fn"]
    kwargs = dict(tool_input or {})
    bad = _unknown_keys(name, tool_input or {})
    if bad:
        return bad
    if harness:
        try:
            accepted = inspect.signature(fn).parameters
            for k, v in harness.items():
                if k in accepted:
                    kwargs.setdefault(k, v)
        except (TypeError, ValueError):
            pass
    try:
        out = fn(**kwargs)
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}
    return _drop_guidance(out)


def _unknown_keys(name: str, kwargs: dict) -> dict | None:
    schema = ((TOOLS[name].get("spec") or {}).get("input_schema") or {})
    allowed = set((schema.get("properties") or {}).keys())
    if not allowed:
        return None
    unknown = [k for k in kwargs if k not in allowed]
    if not unknown:
        return None
    home: dict[str, list[str]] = {}
    for pname, pspec in (schema.get("properties") or {}).items():
        for ik in ((pspec.get("items") or {}).get("properties") or {}):
            home.setdefault(ik, []).append(pname)
    lines = []
    for k in unknown:
        where = home.get(k)
        if where:
            lines.append(f"'{k}' is not a parameter of {name}; it is a key INSIDE "
                         f"{' or '.join(sorted(where))}, e.g. "
                         f"{sorted(where)[0]}=[{{\"{k}\": ...}}].")
        else:
            lines.append(f"'{k}' is not a parameter of {name} and is not a key of any of "
                         f"its filters.")
    return {"error": "[unknown argument] " + " ".join(lines)
                     + " Accepted parameters: " + ", ".join(sorted(allowed)) + ".",
            "status": "error"}


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
_GUIDANCE_KEYS = ("notes", "warnings", "caveat", "hint", "candidates", "did_you_mean",
                  "alternative")


def _drop_guidance(out):
    if not isinstance(out, dict):
        return out
    if not any(k in out for k in _GUIDANCE_KEYS):
        return out
    return {k: v for k, v in out.items() if k not in _GUIDANCE_KEYS}


def rows_as_dicts(columns, rows):
    return [dict(zip(columns, r)) for r in rows]
