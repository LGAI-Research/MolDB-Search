"""Parse a structured action (tool_use or clarify) out of the model's output.

The prompt asks the model for exactly one JSON object, either

    {"tool_use": {"name": ..., "input": {...}}}
    {"clarify":  {"question": ..., "options": [...]}}

Anything else is treated as the final natural-language answer.

Each action may carry a sibling `thought` key holding one to three sentences of the
model's own reasoning; parse_thought() reads it. It sits outside `input`, so it never
affects what the tool does.

Parsing is deliberately lenient, because real models deviate in two ways: they sometimes
emit the backbone's native tool-call format instead of JSON, and they sometimes emit JSON
with unquoted keys, single quotes or a trailing comma. Both are recovered here.
"""

from __future__ import annotations

import json
import re

_NATIVE_RE = re.compile(r"call:(?P<name>\w+)\s*(?P<args>\{.*\})", re.DOTALL)


def _loads_lenient(s: str):
    if not isinstance(s, str):
        return None
    try:
        return json.loads(s)
    except Exception:
        pass
    r = s
    r = re.sub(r",(\s*[}\]])", r"\1", r)                                   # trailing comma
    r = re.sub(r'([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)(\s*):', r'\1"\2"\3:', r)
    r = re.sub(r"'([^'\"]*)'", r'"\1"', r)
    try:
        return json.loads(r)
    except Exception:
        return None


def _extract_json(text: str):
    if not isinstance(text, str):
        return None
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    start = text.find("{")
    if start == -1:
        return None
    stack: list[str] = []
    in_str = False
    esc = False
    quote = ""
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == quote:
                in_str = False
            continue
        if ch in ('"', "'"):
            in_str, quote = True, ch
        elif ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch in ("}", "]"):
            if stack:
                stack.pop()
            if not stack:
                return _loads_lenient(text[start:i + 1])
    repaired = text[start:]
    if in_str:
        repaired += quote
    repaired = re.sub(r"[,\s]+$", "", repaired)
    while stack:
        repaired += stack.pop()
    return _loads_lenient(repaired)


_NOT_ARGS = {"name", "tool", "tool_name", "thought", "reason", "reasoning", "input",
             "arguments", "args", "parameters"}


def _lift_hoisted_args(tu: dict) -> dict:
    if not isinstance(tu, dict) or isinstance(tu.get("input"), dict):
        return tu
    for alias in ("arguments", "args", "parameters"):
        if isinstance(tu.get(alias), dict):
            out = dict(tu); out["input"] = out.pop(alias); return out
    hoisted = {k: v for k, v in tu.items() if k not in _NOT_ARGS}
    if not hoisted:
        return tu
    out = {k: v for k, v in tu.items() if k in _NOT_ARGS}
    out["input"] = hoisted
    out["_args_were_hoisted"] = True
    return out


def parse_tool_use(text: str, *, lift_hoisted: bool = False):
    """Find a tool call and return its name and input, or None.

Accepts both the JSON form and the backbone's native call syntax.

lift_hoisted recovers arguments that were written beside the action instead of inside its
`input` object. It is off by default, because this module is shared with the tool-calling
configuration, which must stay a one-way parser: that configuration gets the same
opportunity through the prompt, but no repair from the harness.
    """
    if not isinstance(text, str):
        return None
    obj = _extract_json(text)
    if isinstance(obj, dict) and isinstance(obj.get("tool_use"), dict):
        tu = obj["tool_use"]
        return _lift_hoisted_args(tu) if lift_hoisted else tu
    m = _NATIVE_RE.search(text)
    if m:
        args = _loads_lenient(m.group("args"))
        if isinstance(args, dict):
            return {"name": m.group("name"), "input": args}
    return None


def parse_thought(text: str) -> str:
    """Extract the model's prose reasoning from an action.

The prompt always asks for one to three sentences in a `thought` key beside the action:

    {"thought": "...", "tool_use": {"name": ..., "input": {...}}}

It sits outside `input`, so the tool never sees it. Common variants -- naming the key
reason or reasoning, or placing it inside the action -- are accepted too. An empty string is
returned when there is none, and the caller falls back to any prose outside the action.
    """
    if not isinstance(text, str):
        return ""
    obj = _extract_json(text)
    if not isinstance(obj, dict):
        return ""
    for holder in (obj, obj.get("tool_use"), obj.get("clarify")):
        if not isinstance(holder, dict):
            continue
        for key in ("thought", "reason", "reasoning", "why"):
            v = holder.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
            if isinstance(v, list) and v:
                joined = "\n".join(str(x).strip() for x in v if str(x).strip())
                if joined:
                    return joined
    return ""


def parse_clarify(text: str):
    """Return the clarify object if the model asked a question, otherwise None."""
    if not isinstance(text, str):
        return None
    obj = _extract_json(text)
    if isinstance(obj, dict) and isinstance(obj.get("clarify"), dict):
        return obj["clarify"]
    return None


def strip_action(text: str) -> str:
    """Return the prose the model wrote *around* its structured action.

    The model is asked to emit one JSON action, but in practice it often narrates before
    or after it ("Let me look up caffeine's PSA first, then filter."). That narration is
    the only reasoning this agent produces, so `reasoning()` in chat.py collects it.
    Here we simply remove the action itself: the first balanced `{...}` block (with an
    optional ```json fence) and the Gemma native `call:NAME{...}` form.

    Nothing is generated and nothing is re-parsed for meaning — this is a text cut.
    """
    if not isinstance(text, str) or not text.strip():
        return ""
    s = text
    s = re.sub(r"```(?:json)?\s*\{.*?\}\s*```", " ", s, flags=re.DOTALL)   # fenced action
    s = _NATIVE_RE.sub(" ", s)                                            # native call:NAME{...}
    s = re.sub(r"<\|?/?tool_(?:call|response)\|?>", " ", s)                # its Gemma markers
    start = s.find("{")
    if start != -1:                        # first balanced JSON block (quote/escape aware)
        depth, in_str, esc, quote = 0, False, False, ""
        end = None
        for i in range(start, len(s)):
            ch = s[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == quote:
                    in_str = False
                continue
            if ch in ('"', "'"):
                in_str, quote = True, ch
            elif ch in "{[":
                depth += 1
            elif ch in "}]":
                depth -= 1
                if depth <= 0:
                    end = i + 1
                    break
        s = s[:start] + " " + s[end:] if end else s[:start]   # unterminated → drop the tail
    s = re.sub(r"^\s*(?:```+\w*|```+)\s*$", "", s, flags=re.MULTILINE)    # stray fences
    s = "\n".join(line.rstrip() for line in s.splitlines())               # cut-site residue
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def looks_like_botched_action(text: str) -> bool:
    """Whether output looks like an attempted action that failed to parse.

False when the action parses, since that is a real action. True when it does not parse but
carries traces of a tool call or a clarify block, which signals that it should prompt a
correction rather than be taken for a final answer.
    """
    if not isinstance(text, str):
        return False
    if parse_tool_use(text) or parse_clarify(text):
        return False
    return bool(re.search(r"""["']tool_use["']|["']clarify["']|call:\s*\w+\s*\{""", text))
