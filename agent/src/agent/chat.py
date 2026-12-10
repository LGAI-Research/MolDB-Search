"""The tool-use multi-turn chat harness.

One call to send() runs the loop: call the model, execute the tool if the reply is a
tool_use, append the tool_result, and call again, until the model produces a final answer
or the step budget runs out. Context accumulates in self.messages.

The loop adds four things on top of a plain model call:

  self-correction   every tool_result is classified by severity (see correction.py) and a
                    `_directive` is attached telling the model what to do next. Retries are
                    bounded, and an identical failing call is not retried.
  clarification     if the model emits a clarify block the turn ends and the question is
                    returned to the caller.
  answer grounding  SMILES in the final answer are checked against the rows the search
                    actually returned; a mismatch attaches a warning rather than silently
                    passing.
  reasoning record  the model writes a sibling `thought` key next to each action, and the
                    harness records it together with deterministic signals it derived from
                    the run itself (how the request was interpreted, which conditions were
                    applied). Prose from the model and harness-derived facts are labelled
                    separately so they are never confused.

Run artefacts are written under outputs/<agent version>/<date>/<model>/ with history/
(human readable), devlog/ (developer detail) and reasoning/ sharing one timestamp.
"""

from __future__ import annotations

import csv
import datetime
import json
import re
import time
from pathlib import Path
from typing import Any

from ..domain import (answer_smiles, appconfig, llm_input, output_format, properties, scale,
                      structure as _structure)
from ..tools import run_tool, tool_specs
from . import clarification, correction, grounding, parsing
from .prompt import build_system_prompt

_VERSION_DIR = Path(__file__).resolve().parents[2]
_VERSION = _VERSION_DIR.name


def _indent(text: str, n: int = 4) -> str:
    pad = " " * n
    return "\n".join(pad + line for line in str(text).splitlines())


_HARNESS_ONLY_KEYS = ("completeness", "exact", "method")


_UI_ROWS_PER_EVENT = 2000


def _emit(chat, kind: str, **data) -> None:
    cb = getattr(chat, "on_event", None)
    if cb is None:
        return
    try:
        cb({"type": kind, **data})
    except Exception:
        pass


def _scale_summary() -> str:
    try:
        return scale.summary()
    except Exception as e:
        return f"<unavailable: {type(e).__name__}>"


_FINAL_RE = re.compile(r"^\s*FINAL\s*:\s*(?!IMPOSSIBLE\b)(.+?)\s*$",
                       re.IGNORECASE | re.MULTILINE)
_CMP_RE = re.compile(r"(>=|<=|==|=|>|<)")
_CMP_OP = {">=": "ge", "<=": "le", ">": "gt", "<": "lt", "=": "eq", "==": "eq"}


def _final_inequality(thought: str) -> dict | None:
    hits = _FINAL_RE.findall(thought or "")
    if not hits:
        return None
    line = hits[-1].strip().rstrip(".")
    parts = _CMP_RE.split(line)
    if len(parts) < 3:
        return None
    lhs, sym, rhs = parts[0], parts[1], "".join(parts[2:])
    try:
        val = float(re.sub(r"[^0-9eE+\-.]", "", rhs) or "nan")
    except ValueError:
        val = float("nan")
    return {"lhs": lhs.strip(), "op": _CMP_OP.get(sym), "value": val, "line": line}


def _derivation_vs_call(thought: str, tool_name: str, tool_input: dict) -> str | None:
    if tool_name not in ("search_molecules", "aggregate_molecules"):
        return None
    fin = _final_inequality(thought)
    if not fin:
        return None
    exprs = [pf for pf in (tool_input or {}).get("property_filters") or []
             if isinstance(pf, dict) and pf.get("expr")]
    if not exprs:
        return None
    want = properties._norm_sql(fin["lhs"]).lower()
    for pf in exprs:
        got = properties._norm_sql(str(pf.get("expr"))).lower()
        if got != want:
            continue
        v = pf.get("value")
        if (fin["value"] == fin["value"] and isinstance(v, (int, float))
                and float(v) != fin["value"]):
            return (f"your FINAL line reads '{fin['line']}' but the filter you sent carries "
                    f"value={v}")
        if fin["op"] and pf.get("op") and pf["op"] != fin["op"]:
            return (f"your FINAL line reads '{fin['line']}' but the filter you sent carries "
                    f"op=\"{pf['op']}\"")
        return None
    sent = " / ".join(str(pf.get("expr")) for pf in exprs)
    return (f"your FINAL line derives '{fin['lhs']}' but the formula you sent is '{sent}'")


def _missing_requested_properties(request_text: str, tool_name: str, tool_input: dict) -> set:
    if tool_name not in ("search_molecules", "aggregate_molecules") or not request_text:
        return set()
    try:
        mentioned = properties.mentioned_properties(request_text)
    except Exception:
        return set()
    if not mentioned:
        return set()
    used: set = set()
    def _key_of(name) -> str:
        r = properties.resolve_property(name)
        return r.get("code") or r.get("derived") or str(name).lower()

    for pf in (tool_input.get("property_filters") or []):
        used.update(_pf_keys(pf))
    for key in ("value_property", "property"):
        v = tool_input.get(key)
        if isinstance(v, str) and v:
            used.add(_key_of(v))
    return {m for m in mentioned if m not in used}


_UPPER_OPS = {"le", "lt", "low", "very_low"}
_LOWER_OPS = {"ge", "gt", "high", "very_high"}


def _bound_kind(op) -> str:
    o = str(op or "").strip().lower()
    if o in _UPPER_OPS:
        return "upper"
    if o in _LOWER_OPS:
        return "lower"
    if o == "between":
        return "range"
    return "exact"


def _fold_bounds(kinds: set) -> str:
    if not kinds:
        return "exact"
    if "exact" in kinds:
        return "exact"
    if "range" in kinds or {"upper", "lower"} <= kinds:
        return "range"
    return next(iter(kinds))


_BOUND_SENTENCE = {
    "upper": ("{p} here is an UPPER bound - it removes molecules above the value, not below it. "
              "An upper bound cannot impose a minimum."),
    "lower": ("{p} here is a LOWER bound - it removes molecules below the value, not above it. "
              "A lower bound cannot impose a maximum."),
    "range": ("{p} here is bounded on BOTH ends, so it imposes a maximum and a minimum at once. "
              "Check that both ends were intended: a bound added only to tidy the result is "
              "still a condition the user did not ask for."),
    "exact": "{p} here is pinned to an EXACT value, which fixes both ends.",
}


def _unrequested_properties(request_text: str, tool_name: str, tool_input: dict) -> dict:
    if tool_name not in ("search_molecules", "aggregate_molecules") or not request_text:
        return set()
    try:
        mentioned = properties.mentioned_properties(request_text)
    except Exception:
        return set()
    if not mentioned:
        return set()
    mentioned = set(mentioned)

    def _key_of(name) -> str:
        r = properties.resolve_property(name)
        return r.get("code") or r.get("derived") or str(name).lower()

    extra: dict = {}
    for pf in (tool_input.get("property_filters") or []):
        for k in _pf_keys(pf):
            if k not in mentioned:
                extra.setdefault(k, set()).add(_bound_kind(pf.get("op")))
    return {k: _fold_bounds(v) for k, v in extra.items()}


def _element_full_name(sym) -> str | None:
    s = str(sym or "").strip()
    if not s or not s.isalpha() or len(s) > 2:
        return None
    s = s[0].upper() + s[1:].lower()
    try:
        from rdkit import Chem as _C
        pt = _C.GetPeriodicTable()
        return pt.GetElementName(pt.GetAtomicNumber(s)).lower()
    except Exception:
        return None


def _missing_requested_structures(request_text: str, tool_name: str, tool_input: dict) -> list:
    if tool_name not in ("search_molecules", "aggregate_molecules") or not request_text:
        return []
    try:
        conds = []
        for key in ("structure_filters", "count_filters", "path_filters"):
            v = tool_input.get(key)
            if isinstance(v, list):
                conds += [c for c in v if isinstance(c, dict)]
        classes = _structure.mentioned_compound_classes(request_text)
        missing = [k for k in sorted(classes) if not _structure.class_is_covered(k, conds)]
        if not any(c.get("smarts") or c.get("smarts_a") or c.get("smarts_b") for c in conds):
            used = set()
            for c in conds:
                for f in ("group", "group_a", "group_b"):
                    g = c.get(f)
                    if isinstance(g, str) and g:
                        rg = _structure.resolve_group(g)
                        if rg.get("status") == "ok":
                            used.add(rg["group"])
                for f in ("element", "elements_only"):
                    v = c.get(f)
                    for e in ([v] if isinstance(v, str) else (v if isinstance(v, list) else [])):
                        if not isinstance(e, str) or not e:
                            continue
                        for cand in (e, _element_full_name(e)):
                            if not cand:
                                continue
                            rg = _structure.resolve_group(cand)
                            if rg.get("status") == "ok":
                                used.add(rg["group"])
            for g in sorted(_structure.mentioned_groups(request_text)):
                if g not in used:
                    missing.append(g)
        return missing
    except Exception:
        return []


def _contradictory_elements_only(tool_input: dict) -> str | None:
    sfs = [c for c in (tool_input.get("structure_filters") or []) if isinstance(c, dict)]
    allowed = None
    for c in sfs:
        if c.get("elements_only") and c.get("present", True):
            allowed = {str(e).upper() for e in c["elements_only"]}
    if not allowed:
        return None
    needs_o = {"hydroxyl", "alcohol", "ester", "carboxyl", "ether", "ketone", "aldehyde"}
    needs_n = {"amine", "amide", "nitro"}
    bad = []
    for c in sfs + [c for c in (tool_input.get("count_filters") or []) if isinstance(c, dict)]:
        g = c.get("group")
        if not isinstance(g, str) or not c.get("present", True):
            continue
        rg = _structure.resolve_group(g)
        name = str(rg.get("group") or "").lower()
        if name in needs_o and "O" not in allowed:
            bad.append(f"{name} (needs O)")
        elif name in needs_n and "N" not in allowed:
            bad.append(f"{name} (needs N)")
    if not bad:
        return None
    return ("[contradictory conditions] structure_filters restricts the whole molecule to "
            + "/".join(sorted(allowed)) + " (elements_only), which makes " + ", ".join(bad)
            + " impossible to match — nothing can satisfy both. elements_only is a whole-molecule "
              "restriction, not a way to say 'mostly hydrocarbon'. Drop it, widen it to include the "
              "heteroatoms those groups need, or put the alternatives in an or_tag bucket instead.")


_PATH_ELEMENT_WORDS = {
    "C": ("탄소", "carbon"), "N": ("질소", "nitrogen"), "O": ("산소", "oxygen"),
    "S": ("황", "sulfur", "sulphur"),
}


def _unrestricted_linker_elements(request_text: str, tool_name: str, tool_input: dict) -> list:
    if tool_name != "build_substructure_query":
        return []
    if str(tool_input.get("mode") or "").strip().lower() != "linker":
        return []
    if str(tool_input.get("atom") or "*").strip() not in ("*", "", "[*]"):
        return []
    low = str(request_text or "").lower()
    return [sym for sym, words in _PATH_ELEMENT_WORDS.items()
            if any(w in low for w in words)]


def _strip_harness_only(payload: dict) -> dict:
    if not isinstance(payload, dict) or not any(k in payload for k in _HARNESS_ONLY_KEYS):
        return payload
    return {k: v for k, v in payload.items() if k not in _HARNESS_ONLY_KEYS}


def _truncate_smiles_for_llm(payload: dict, max_rows: int, directives: bool = True) -> dict:
    if not isinstance(payload, dict):
        return payload
    rows = payload.get("results")
    if not isinstance(rows, list) or not rows:
        return payload
    total = len(rows)
    scope = payload.get("result_scope")
    if scope not in ("complete", "partial", "unknown"):
        scope = "partial" if (payload.get("completeness") or {}).get("exhaustive") is False else "complete"
    if total <= max_rows and scope == "complete":
        return payload
    out = dict(payload)
    shown = min(total, max_rows)
    out["results"] = rows[:shown]
    out["shown_to_you"] = shown
    out["result_scope"] = scope
    if scope == "partial":
        out["secured_so_far"] = total
        why = (payload.get("completeness") or {}).get("stop_reason") or "budget"
        _facts = (
            f"NOT AN EXHAUSTIVE SEARCH. The search stopped early (reason: {why}) after securing {total} "
            f"matching substances, and the first {shown} of them - in the order the result came back - are "
            f"passed here in detail as a preview (SMILES included). The database certainly contains MORE "
            f"matches than {total} - this number is a lower bound, not a total.")
        _howto = (
            f" When answering you must say "
            f"'at least {total} were found (the search was not exhaustive)', never 'found {total} in total'. "
            f"Cover only the {shown} received here in the detailed summary/table (do not guess or fill "
            f"unreceived molecules with placeholders). If the user needs the true total, tell them to narrow "
            f"the conditions or ask for a count instead.")
        out["_results_note"] = _facts + (_howto if directives else "")
    elif scope == "unknown":
        out["secured_so_far"] = total
        _facts = (
            f"{total} substances matching the conditions were secured, and the first {shown} of them - in the "
            f"order the result came back - are passed here in detail as a preview (SMILES included). Whether "
            f"{total} is all of them could not be determined")
        _howto = (
            f", so say '{total} were found' and do NOT call it a "
            f"total. Cover only the {shown} received here in the detailed summary/table (do not guess or fill "
            f"unreceived molecules with placeholders).")
        out["_results_note"] = _facts + (_howto if directives else ".")
    else:
        out["total_found"] = total
        _facts = (
            f"{total} substances match the conditions in total, and the first {shown} of them - in the order "
            f"the result came back - are passed here in detail as a preview (SMILES included). The remaining "
            f"{total - shown} were not passed to you.")
        _howto = (
            f" When answering, state the total first in the form "
            f"'Found {total} in total, and summarizing {shown} of them...', and cover only the {shown} received "
            f"here in the detailed summary/table (do not guess or fill unreceived molecules with placeholders).")
        out["_results_note"] = _facts + (_howto if directives else "")
    return out


_OP = {"ge": ">=", "le": "<=", "gt": ">", "lt": "<", "eq": "=", "between": "between"}


def _cond_value(c: dict) -> str:
    op = _OP.get(str(c.get("op")), str(c.get("op") or ""))
    v, u = c.get("value"), c.get("unit")
    v2, u2 = c.get("value2"), c.get("unit2")
    lo = f"{v}{(' ' + str(u)) if u else ''}"
    if op == "between" and v2 is not None:
        hi = f"{v2}{(' ' + str(u2 or u)) if (u2 or u) else ''}"
        return f"{lo} ~ {hi}"
    return f"{op} {lo}".strip()


def _property_text(c: dict) -> str:
    if c.get("expr"):
        key = properties.expr_matches_derived(c["expr"])
        same = f" (= {properties.DERIVED[key]['name']})" if key else ""
        return f"expression {c['expr']}{same} {_cond_value(c)}"
    return f"property {c.get('property')} {_cond_value(c)}"


def _pf_keys(pf: dict) -> list:
    if not isinstance(pf, dict):
        return []
    if pf.get("property"):
        r = properties.resolve_property(pf["property"])
        return [r.get("code") or r.get("derived") or str(pf["property"]).lower()]
    if pf.get("expr"):
        k = properties.expr_matches_derived(pf["expr"])
        if k:
            return [k]
        pe = properties.parse_expression(pf["expr"])
        return list(pe.get("codes") or []) if pe.get("status") == "ok" else []
    return []


def _structure_text(c: dict) -> str:
    neg = "" if c.get("present", True) else " (absent)"
    if c.get("group"):
        return f"functional group {c['group']}{neg}"
    if c.get("smarts"):
        return f"SMARTS {c['smarts']}{neg}"
    if c.get("element"):
        return f"element {c['element']}{neg}"
    if c.get("isotope"):
        iso = c["isotope"]
        return f"isotope {iso.get('element')}-{iso.get('mass')}{neg}"
    if c.get("elements_only"):
        only = ','.join(map(str, c['elements_only']))
        # Spelled out rather than reusing the generic "{neg}" suffix: "elements limited to O only
        # (absent)" is easily misread as "no O", when it means "NOT limited to only O", i.e. at
        # least one other element is also present.
        if c.get("present", True):
            return f"elements limited to {only} only"
        return f"NOT limited to {only} only (i.e. at least one other element present)"
    return str(c)


def _count_text(c: dict) -> str:
    what = c.get("smarts") or c.get("element") or c.get("feature") or c.get("group")
    return f"count of {what} {_cond_value(c)}"


def _path_text(c: dict) -> str:
    a = c.get("group_a") or c.get("smarts_a")
    b = c.get("group_b") or c.get("smarts_b")
    els = c.get("elements")
    tail = f" (path atoms restricted to {','.join(map(str, els))})" if els else ""
    return f"atoms between {a} and {b} {_cond_value(c)}{tail}"


def _split_or_tag(conds: list) -> tuple[list[dict], dict[str, list[dict]]]:
    plain: list[dict] = []
    grouped: dict[str, list[dict]] = {}
    for c in conds:
        if not isinstance(c, dict):
            continue
        tag = c.get("or_tag")
        if tag:
            grouped.setdefault(str(tag), []).append(c)
        else:
            plain.append(c)
    return plain, grouped


def _render_conditions(tool: str, inp: dict) -> list[str]:
    if not isinstance(inp, dict):
        return []
    out: list[str] = []
    prop_plain, prop_or = _split_or_tag(inp.get("property_filters") or [])
    struct_plain, struct_or = _split_or_tag(inp.get("structure_filters") or [])
    for c in prop_plain:
        out.append(_property_text(c))
    for c in struct_plain:
        out.append(_structure_text(c))
    or_tags = list(dict.fromkeys(list(prop_or) + list(struct_or)))
    for tag in or_tags:
        parts = [_property_text(c) for c in prop_or.get(tag, [])] + \
                [_structure_text(c) for c in struct_or.get(tag, [])]
        if parts:
            out.append("at least one of (OR): " + " / ".join(parts))
    count_plain, count_or = _split_or_tag(inp.get("count_filters") or [])
    for c in count_plain:
        out.append(_count_text(c))
    for tag, members in count_or.items():
        out.append("at least one of (OR): " + " / ".join(_count_text(c) for c in members))
    path_plain, path_or = _split_or_tag(inp.get("path_filters") or [])
    for c in path_plain:
        out.append(_path_text(c))
    for tag, members in path_or.items():
        out.append("at least one of (OR): " + " / ".join(_path_text(c) for c in members))
    sim = inp.get("similarity")
    if isinstance(sim, dict):
        ref = sim.get("name") or sim.get("smiles")
        out.append(f"similarity to {ref} >= {sim.get('threshold', 0.5)}"
                   + (" (sorted by similarity)" if sim.get("sort") else ""))
    srt = inp.get("sort")
    if isinstance(srt, dict):
        out.append(f"sort by {srt.get('property')} {srt.get('direction')}, top k")
    handled = {"property_filters", "structure_filters", "count_filters",
               "path_filters", "similarity", "sort"}
    for k, v in inp.items():
        if k in handled:
            continue
        out.append(f"{k}={json.dumps(v, ensure_ascii=False)}"
                   if not isinstance(v, str) else f"{k}={v}")
    return out


def _diff_conditions(prev: list[str], cur: list[str]) -> list[str]:
    added = [c for c in cur if c not in prev]
    dropped = [c for c in prev if c not in cur]
    if not added and not dropped:
        return ["(same conditions - re-called without changing anything)"]

    def subject(c: str) -> str:
        return " ".join(c.split()[:2])

    out, used_a, used_d = [], set(), set()
    for i, a in enumerate(added):
        cands = [j for j, d in enumerate(dropped)
                 if j not in used_d and subject(d) == subject(a)]
        if len(cands) == 1 and sum(1 for x in added if subject(x) == subject(a)) == 1:
            j = cands[0]
            out.append(f"changed: {dropped[j]} -> {a}")
            used_a.add(i)
            used_d.add(j)
    out += [f"added: {a}" for i, a in enumerate(added) if i not in used_a]
    out += [f"dropped: {d}" for j, d in enumerate(dropped) if j not in used_d]
    return out


def _fmt_outcome(out: dict) -> str:
    if not out:
        return "(no result)"
    return ", ".join(f"{k}={v}" for k, v in out.items() if v is not None)


def _pretty_dict_body(text: str) -> str:
    stripped = text.lstrip()
    prefix, body = "", text
    if stripped.startswith("tool_result:"):
        prefix, body = "tool_result:\n", stripped[len("tool_result:"):].strip()
    try:
        obj = json.loads(body)
    except (ValueError, TypeError):
        return text
    if not isinstance(obj, (dict, list)):
        return text
    return prefix + json.dumps(obj, ensure_ascii=False, indent=2)


def _safe_component(name: str) -> str:
    s = re.sub(r"[^0-9A-Za-z._-]+", "_", str(name).strip()).strip("._-")
    return s or "unknown-model"


def _derive_model_name(pipe) -> str:
    model = getattr(pipe, "model", None)
    cfg = getattr(model, "config", None)
    raw = None
    for obj, attr in ((model, "name_or_path"), (cfg, "_name_or_path"), (pipe, "model_name")):
        if obj is None:
            continue
        val = getattr(obj, attr, None)
        if val:
            raw = str(val)
            break
    if not raw:
        return "unknown-model"
    if "models--" in raw:
        raw = raw.split("models--", 1)[1].split("/", 1)[0].replace("--", "/")
    name = raw.rstrip("/").split("/")[-1]        # 'org/name' -> 'name'
    return name or "unknown-model"


class Chat:
    def __init__(self, pipe, specs=None, system_base=None, max_new_tokens: int = 2048,
                 temperature: float = 0.0, max_steps: int = 12, verbose: Any = True,
                 max_corrections: int = 5, ground_check: bool = True, ground_retry: bool = False,
                 append_result_list: bool = True, result_format: str | None = None,
                 model_name: str | None = None,
                 inject_smiles: bool | None = None, max_smiles_rows: int | None = None,
                 applied_conditions: bool | None = None,
                 seed: int | None = None, cot: bool = True):
        self.pipe = pipe
        self.specs = specs if specs is not None else tool_specs()
        self.max_new_tokens = max_new_tokens
        self.temperature = temperature
        self.seed = seed
        self.max_steps = max_steps
        self.verbose = verbose
        self.max_corrections = max_corrections
        self.ground_check = ground_check
        self.ground_retry = ground_retry
        self.append_result_list = append_result_list
        self.result_format = result_format or output_format.result_list_format()
        #                             answer.inject_smiles.
        self.inject_smiles = (answer_smiles.inject_smiles() if inject_smiles is None
                              else bool(inject_smiles))
        self.applied_conditions = (answer_smiles.applied_conditions() if applied_conditions is None
                                   else bool(applied_conditions))
        self.max_smiles_rows = (llm_input.max_smiles_rows() if max_smiles_rows is None
                                else max(0, int(max_smiles_rows)))
        self.model_name = model_name or _derive_model_name(pipe)
        self.system_base = system_base
        self.cot = bool(cot)
        self._plan_captured = False
        self._plan_msg_idx: int | None = None
        sys_text = build_system_prompt(self.specs, base=system_base, cot=self.cot)
        self.messages = [{"role": "system", "content": [{"type": "text", "text": sys_text}]}]
        self._msg_elapsed: list[float | None] = [None]
        self._last_empty_raw: str | None = None
        self._forced_final = False
        self._msg_extra: dict[int, dict] = {}
        self._last_results: dict | None = None
        self._last_aggregate: dict | None = None
        self._last_aggregate_at = -1
        self.on_event = None
        self._turn_start = 0
        self._results_log: list[dict] = []
        self._thoughts: dict[int, str] = {}

    @property
    def last_aggregate(self) -> dict | None:
        """The most recent aggregate_molecules result: status, matched count, mean, min, max, median,
standard deviation. Exposed so a caller can map it into its own output format; the agent
does not know or assume how that mapping is done.
        """
        return self._last_aggregate

    def history(self, tracking: bool = False):
        """Return the conversation, or write a full trace to disk and return its path.

With tracking off, a list of (role, text) turns. With tracking on, the whole trace --
question, tool choice, tool input, result, answer, with the elapsed time of each step -- is
written under the run's output directory, split into a readable history and a developer log,
and the reasoning record is written beside them under the same timestamp.
        """
        if not tracking:
            turns = []
            for idx, m in enumerate(self.messages):
                if m["role"] == "system":
                    continue
                text = "".join(c.get("text", "") for c in m["content"])
                if m["role"] == "user" and text.startswith("tool_result:"):
                    continue
                if m["role"] == "assistant":
                    extra = self._msg_extra.get(idx)
                    if extra and extra.get("harness_answer"):
                        text = extra["harness_answer"]
                turns.append((m["role"], text))
            return turns
        text = self._tracking_text()
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        path = self._save_history(text, "history", ts)
        dev_txt = self._save_devlog(self._dev_text(), ts)
        rsn_txt = self._save_reasoning(ts)
        return path

    def reasoning(self, as_text: bool = False):
        """Step-by-step record of how the model arrived at its answer.

Each step carries the model's own prose reasoning and, separately, the deterministic signals
the harness reconstructed from the run (how the request was interpreted, what was revised,
what the outcome was). The two are never merged, because they have different authorities:
one is what the model said, the other is what actually happened.
        """
        steps: list[dict] = []
        n = 0
        prev_conds: list[str] | None = None
        prev_step = None
        for idx, m in enumerate(self.messages):
            if m.get("role") != "assistant":
                continue
            text = "".join(c.get("text", "") for c in m.get("content", []))
            call = parsing.parse_tool_use(text, lift_hoisted=True)
            clar = parsing.parse_clarify(text)
            is_plan = (idx == self._plan_msg_idx) and not call and not clar
            if not call and not clar and not is_plan:
                continue
            n += 1
            el = self._msg_elapsed[idx] if idx < len(self._msg_elapsed) else None
            step: dict[str, Any] = {
                "step": n, "msg_idx": idx, "by": "model",
                "kind": "tool_use" if call else ("clarify" if clar else "plan"),
                "elapsed_sec": (round(el, 2) if el is not None else None),
                "thought": self._thought_of(idx),
                "thought_by": ("model" if self._thought_of(idx) else None),
            }
            directive = self._directive_before(idx)
            if directive:
                step["prompted_by"] = directive
            if clar:
                step["clarify"] = clar
                steps.append(step)
                continue
            if is_plan:
                steps.append(step)
                continue
            step["tool"] = call.get("name")
            step["tool_input"] = call.get("input", {}) or {}
            conds = _render_conditions(step["tool"], step["tool_input"])
            step["interpretation"] = conds
            if prev_conds is not None:
                changed = _diff_conditions(prev_conds, conds)
                if changed:
                    step["revision"] = {"vs_step": prev_step, "changed": changed}
            prev_conds, prev_step = conds, n
            out, notes = self._outcome_of(idx)
            step["outcome"] = out
            if notes:
                step["harness_notes"] = notes
            steps.append(step)
        g = self._grounding_step(len(steps) + 1)
        if g:
            steps.append(g)
        if not as_text:
            return steps
        return self._reasoning_text(steps)

    def _reasoning_text(self, steps: list[dict]) -> str:
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        n_act = sum(1 for s in steps if s.get("by") == "model")
        n_rev = sum(1 for s in steps if s.get("revision"))
        n_dir = sum(1 for s in steps if s.get("prompted_by"))
        n_prose = sum(1 for s in steps if s.get("thought"))
        n_model_act = sum(1 for s in steps if s.get("kind") in ("tool_use", "clarify", "plan"))
        head = ("The model's own natural-language reasoning (thought) plus the signals the "
                "harness reconstructed from the artifacts.")
        lines = ["=" * 72,
                 f"REASONING TRACE  |  {_VERSION}  |  {self.model_name}  |  {ts}",
                 "=" * 72,
                 f"{head} The final answer is excluded (that is the answer).",
                 f"model-written steps {n_prose}/{n_model_act}",
                 f"model actions {n_act} · condition revisions {n_rev} · "
                 f"self-correction directives received {n_dir}",
                 "  · model thought  = the model's own words on why it made that call (thought)",
                 "  · interpretation = the tool input the model built, rendered as conditions "
                 "(harness render)",
                 "  · revision       = what changed vs the previous call (evidence it adapted)",
                 "  · [harness] tag  = inference/verification done by the harness, not the model",
                 "=" * 72]
        if not steps:
            lines.append("\n(No decision trace - it answered directly without calling a tool.)")
        for s in steps:
            el = s.get("elapsed_sec")
            tinfo = f"  [{el}s]" if el is not None else ""
            if s["kind"] == "grounding":
                mark = "passed" if s["grounded"] else "FAILED"
                lines.append(f"\n[{s['step']}] GROUNDING (evidence check) [harness]  -> {mark}")
                if not s["grounded"]:
                    lines.append(_indent("cited SMILES absent from the results: "
                                         + ", ".join(s["unsupported_smiles"][:10])))
                continue
            lines.append(f"\n[{s['step']}] {s['kind'].upper()}{tinfo}")
            if s.get("prompted_by"):
                lines.append(_indent("[harness] preceding self-correction directive: "
                                     + s["prompted_by"]))
            if s.get("thought"):
                lines.append(_indent("model thought: " + s["thought"]))
            if s["kind"] == "clarify":
                lines.append(_indent("clarify: " + json.dumps(s["clarify"], ensure_ascii=False)))
                continue
            if s["kind"] == "plan":
                continue
            lines.append(_indent(f"read as (tool {s['tool']}):"))
            for cond in (s.get("interpretation") or ["(no conditions)"]):
                lines.append(_indent("- " + cond, 6))
            if s.get("revision"):
                lines.append(_indent(f"changes vs step [{s['revision']['vs_step']}]:"))
                for ch in s["revision"]["changed"]:
                    lines.append(_indent("- " + ch, 6))
            lines.append(_indent("outcome: " + _fmt_outcome(s.get("outcome") or {})))
            for key, label in (("reasons", "impossible/contradiction reasons"),
                               ("notes", "conversions and interpretations applied"),
                               ("warnings", "warnings")):
                vals = (s.get("harness_notes") or {}).get(key)
                for v in (vals or []):
                    lines.append(_indent(f"[harness] {label}: {v}"))
            lines.append(_indent("raw input: " + json.dumps(s["tool_input"], ensure_ascii=False)))
        return "\n".join(lines)

    def _tool_result_after(self, assistant_idx: int) -> dict | None:
        nxt = assistant_idx + 1
        if nxt >= len(self.messages) or self.messages[nxt].get("role") != "user":
            return None
        raw = "".join(c.get("text", "") for c in self.messages[nxt].get("content", []))
        if not raw.startswith("tool_result:"):
            return None
        try:
            payload = json.loads(raw[len("tool_result:"):].strip())
        except Exception:
            return None
        return payload if isinstance(payload, dict) else None

    def _directive_before(self, assistant_idx: int) -> str:
        prv = assistant_idx - 1
        if prv < 0 or self.messages[prv].get("role") != "user":
            return ""
        raw = "".join(c.get("text", "") for c in self.messages[prv].get("content", []))
        if not raw.startswith("tool_result:"):
            return ""
        try:
            payload = json.loads(raw[len("tool_result:"):].strip())
        except Exception:
            return ""
        return str(payload.get("_directive") or "") if isinstance(payload, dict) else ""

    def _outcome_of(self, assistant_idx: int) -> tuple[dict, dict]:
        payload = self._tool_result_after(assistant_idx)
        if payload is None:
            return {"status": "(no result - the turn ended here)"}, {}
        out: dict[str, Any] = {"status": payload.get("status")}
        if isinstance(payload.get("results"), list):
            out["n_results"] = len(payload["results"])
        for k in ("total_found", "shown_to_you", "count", "value", "error", "skipped"):
            if payload.get(k) is not None:
                out[k] = payload[k]
        notes = {k: payload[k] for k in ("reasons", "notes", "warnings")
                 if isinstance(payload.get(k), list) and payload[k]}
        if notes:
            notes["by"] = "harness"
        return out, notes

    def _grounding_step(self, step_no: int) -> dict | None:
        for extra in self._msg_extra.values():
            if isinstance(extra, dict) and extra.get("grounded") is not None:
                return {"step": step_no, "kind": "grounding", "by": "harness",
                        "grounded": bool(extra["grounded"]),
                        "unsupported_smiles": list(extra.get("unsupported_smiles") or [])}
        return None

    def _save_reasoning(self, ts: str) -> str:
        day = ts.split("_")[0] if "_" in ts else datetime.datetime.now().strftime("%Y%m%d")
        base = _VERSION_DIR / "outputs" / self._agent_version_label() / day / self._model_dir() / "reasoning"
        name = f"{_VERSION}_reasoning_{ts}"
        folder = base / name
        folder.mkdir(parents=True, exist_ok=True)
        txt_path = folder / f"{name}.txt"
        txt_path.write_text(self.reasoning(as_text=True), encoding="utf-8")
        (folder / f"{name}.json").write_text(
            json.dumps({"version": _VERSION, "model": self.model_name, "ts": ts,
                        "steps": self.reasoning()}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        return str(txt_path)

    def _tracking_text(self) -> str:
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        lines = ["=" * 72, f"CONVERSATION TRACE  |  {_VERSION}  |  {self.model_name}  |  {ts}",
                 "=" * 72,
                 "time: cumulative from the start of each question (send); "
                 "(+Ns) = delta vs the previous step", "=" * 72]
        step = 0
        prev = None
        for idx, m in enumerate(self.messages):
            role = m["role"]
            text = "".join(c.get("text", "") for c in m["content"])
            if role == "system":
                continue
            is_user_q = role == "user" and not text.startswith("tool_result:")
            if is_user_q:
                prev = None
            el = self._msg_elapsed[idx] if idx < len(self._msg_elapsed) else None
            tinfo = self._timing_suffix(el, prev)
            if el is not None:
                prev = el
            if role == "user" and not is_user_q:
                step += 1
                payload = text[len("tool_result:"):].strip()
                try:
                    payload = json.dumps(json.loads(payload), ensure_ascii=False, indent=2)
                except Exception:
                    pass
                lines.append(f"\n[{step}] TOOL_RESULT (execution result){tinfo}")
                lines.append(_indent(payload))
            elif role == "user":
                step += 1
                lines.append(f"\n[{step}] USER (question){tinfo}")
                lines.append(_indent(text))
            elif role == "assistant":
                step += 1
                call = parsing.parse_tool_use(text, lift_hoisted=True)
                clar = parsing.parse_clarify(text)
                if call:
                    lines.append(f"\n[{step}] TOOL_USE (tool choice)  ->  {call.get('name')}{tinfo}")
                    lines.append(_indent("input (conditions the LLM built):"))
                    lines.append(_indent(json.dumps(call.get("input", {}),
                                                    ensure_ascii=False, indent=2), 6))
                elif clar:
                    lines.append(f"\n[{step}] CLARIFY (follow-up question){tinfo}")
                    lines.append(_indent(json.dumps(clar, ensure_ascii=False, indent=2)))
                else:
                    extra = self._msg_extra.get(idx) or {}
                    final = extra.get("harness_answer") or text
                    lines.append(f"\n[{step}] ASSISTANT (final answer){tinfo}")
                    lines.append(_indent(final))
        return "\n".join(lines)

    def _dev_text(self) -> str:
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        n_dumped = sum(1 for m in self.messages if m.get("role") != "system")
        lines = [
            "=" * 72,
            f"DEVELOPER TRACE - raw LLM input  |  {_VERSION}  |  {ts}",
            "=" * 72,
            "model call: pipe(text=self.messages, generate_kwargs=...)",
            "Chat arguments (all of them; None means the value resolved from config/pipe):",
            f"  - generation : max_new_tokens={self.max_new_tokens}, temperature={self.temperature}",
            f"  - loop       : max_steps={self.max_steps}, max_corrections={self.max_corrections}, "
            f"verbose={self.verbose!r}",
            f"  - checks     : ground_check={self.ground_check}, ground_retry={self.ground_retry}",
            f"  - output     : append_result_list={self.append_result_list}, "
            f"result_format={self.result_format!r}, inject_smiles={self.inject_smiles}",
            f"  - input      : max_smiles_rows={self.max_smiles_rows}",
            "  - logging    : reasoning=always on (the model writes a thought next to its action JSON), "
            f"cot={self.cot} (upfront plan-then-act turn, opt-in experiment)",
            f"  - model/tools: model_name={self.model_name!r}, specs={len(self.specs)}, "
            f"system_base={'<default>' if self.system_base is None else f'<custom {len(str(self.system_base))} chars>'}",
            f"messages: {len(self.messages)} (1 system prompt excluded, {n_dumped} recorded below; nothing truncated)",
        ]
        pm = appconfig.get("model", "prediction_model", None)
        pm_used = ((pm.get("by_version", {}) or {}).get(_VERSION) or pm.get("default")
                   if isinstance(pm, dict) else pm)
        lines += [
            "",
            f"config file: {appconfig.path()}",
            "config values (agent_config.yaml, the ones actually in use):",
            f"  - model.cuda_devices        : {appconfig.get('model', 'cuda_devices', None)!r}",
            f"  - model.prediction_model    : {pm_used}  (resolved for {_VERSION})",
            f"  - search.max_results        : {appconfig.get('search', 'max_results', None)}",
            f"  - scale.mode                : {appconfig.get('scale', 'mode', None)!r}"
            f"  -> active profile: {_scale_summary()}",
            f"  - llm_input.max_smiles_rows : {appconfig.get('llm_input', 'max_smiles_rows', None)}",
            f"  - answer.inject_smiles      : {appconfig.get('answer', 'inject_smiles', None)}",
            f"  - answer.applied_conditions : {appconfig.get('answer', 'applied_conditions', None)}",
            f"  - answer.result_list_format : {appconfig.get('answer', 'result_list_format', None)}",
        ]
        prev = None
        for idx, m in enumerate(self.messages):
            role = m.get("role", "?")
            if role == "system":
                continue
            text = "".join(c.get("text", "") for c in m.get("content", []))
            is_user_q = role == "user" and not text.startswith("tool_result:")
            if is_user_q:
                prev = None
            el = self._msg_elapsed[idx] if idx < len(self._msg_elapsed) else None
            tinfo = self._timing_suffix(el, prev)
            if el is not None:
                prev = el
            lines += ["", "─" * 72, f"[{idx}] role={role}  ({len(text)} chars){tinfo}",
                      "─" * 72, _pretty_dict_body(text)]
            extra = self._msg_extra.get(idx)
            if extra and extra.get("harness_answer") is not None:
                ha = extra["harness_answer"]
                note = (f"{extra.get('injected', 0)} SMILES injected"
                        if ha != text else "no injection (no ID table found etc.) - same as the original")
                lines += ["", "─" * 72,
                          f"[{idx}*] role=harness  ({len(ha)} chars)  <- harness-revised (virtual role; "
                          f"not in messages · what the user/history sees · {note})",
                          "─" * 72, ha]
        return "\n".join(lines)

    def _model_dir(self) -> str:
        return _safe_component(self.model_name)

    @staticmethod
    def _agent_version_label() -> str:
        m = re.search(r"v?(\d+(?:\.\d+)*)", _VERSION)
        return f"agent-v{m.group(1)}" if m else _safe_component(f"agent-{_VERSION}")

    def _save_history(self, text: str, kind: str = "history", ts: str | None = None) -> str:
        ts = ts or datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        day = ts.split("_")[0] if "_" in ts else datetime.datetime.now().strftime("%Y%m%d")
        outdir = _VERSION_DIR / "outputs" / self._agent_version_label() / day / self._model_dir() / kind
        outdir.mkdir(parents=True, exist_ok=True)
        path = outdir / f"{_VERSION}_{kind}_{ts}.txt"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def _save_devlog(self, text: str, ts: str) -> str:
        day = ts.split("_")[0] if "_" in ts else datetime.datetime.now().strftime("%Y%m%d")
        base = _VERSION_DIR / "outputs" / self._agent_version_label() / day / self._model_dir() / "devlog"
        name = f"{_VERSION}_devlog_{ts}"
        folder = base / name
        folder.mkdir(parents=True, exist_ok=True)
        txt_path = folder / f"{name}.txt"
        txt_path.write_text(text, encoding="utf-8")
        self._write_results_csv(folder / f"{_VERSION}_results_{ts}.csv")
        return str(txt_path)

    def _write_results_csv(self, path) -> None:
        logs = [r for r in (self._results_log or [])
                if isinstance(r, dict) and isinstance(r.get("results"), list) and r["results"]]
        if not logs:
            path.write_text("(no molecule results held by the harness - this conversation produced "
                            "no search or generation results)\n",
                            encoding="utf-8")
            return
        cols: list[str] = []
        for res in logs:
            for r in res["results"]:
                if isinstance(r, dict):
                    for k in r:
                        if k not in cols:
                            cols.append(k)
        for pref in ("smiles", "id"):
            if pref in cols:
                cols.remove(pref)
                cols.insert(0, pref)
        fieldnames = ["result_no"] + cols
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            w.writeheader()
            for i, res in enumerate(logs, 1):
                for r in res["results"]:
                    if isinstance(r, dict):
                        w.writerow({"result_no": i, **r})

    def clear(self):
        """Reset the conversation, keeping only the system prompt."""
        self.messages = self.messages[:1]
        self._msg_elapsed = self._msg_elapsed[:1]
        self._msg_extra = {}
        self._last_results = None
        self._last_aggregate = None
        self._last_aggregate_at = -1
        self._results_log = []
        self._plan_captured = False
        self._plan_msg_idx = None
        return self

    def _generate(self):
        gen = {"max_new_tokens": self.max_new_tokens, "do_sample": self.temperature > 0}
        if self.temperature > 0:
            gen["temperature"] = self.temperature
        out = self.pipe(text=self.messages, generate_kwargs=gen)
        raw = out[0]["generated_text"][-1]
        text = self._message_to_text(raw)
        if not str(text).strip():
            self._last_empty_raw = repr(raw)[:2000]
        return text

    @staticmethod
    def _message_to_text(msg) -> str:
        if isinstance(msg, str):
            return msg
        if not isinstance(msg, dict):
            return str(msg)
        content = msg.get("content")
        if isinstance(content, list):
            content = "".join(c.get("text", "") if isinstance(c, dict) else str(c) for c in content)
        if content:
            return content
        for tc in (msg.get("tool_calls") or []):
            fn = (tc or {}).get("function", {}) or {}
            name = fn.get("name") or (tc or {}).get("name")
            if name:
                args = fn.get("arguments", tc.get("arguments", {}))
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except Exception:  # noqa: BLE001
                        pass
                return json.dumps({"tool_use": {"name": name, "input": args}}, ensure_ascii=False)
        return content or ""

    @staticmethod
    def _fmt_elapsed(seconds: float) -> str:
        total = int(seconds) if seconds and seconds > 0 else 0
        m, s = divmod(total, 60)
        return f"{m}m {s:2d}s"

    def _stamp(self, t0) -> str:
        return "" if t0 is None else f"[{self._fmt_elapsed(time.perf_counter() - t0)}] "

    def _timing_suffix(self, el, prev) -> str:
        if el is None:
            return ""
        out = f"  ⏱ {self._fmt_elapsed(el)}"
        if prev is not None and el >= prev:
            out += f" (+{int(round(el - prev))}s)"
        return out

    def _push(self, role: str, text: str, t0=None) -> None:
        self.messages.append({"role": role, "content": [{"type": "text", "text": text}]})
        self._msg_elapsed.append(None if t0 is None else time.perf_counter() - t0)

    def _thought_of(self, msg_idx: int) -> str:
        return self._thoughts.get(msg_idx, "")

    def _capture_thought(self, reply: str) -> None:
        if not isinstance(reply, str):
            return
        thought = parsing.parse_thought(reply)
        if not thought and (parsing.parse_tool_use(reply, lift_hoisted=True) or parsing.parse_clarify(reply)):
            thought = parsing.strip_action(reply)
        if thought and thought.strip():
            self._thoughts[len(self.messages) - 1] = thought.strip()

    def _append_tool_result(self, payload: dict, t0=None) -> None:
        view = _strip_harness_only(_truncate_smiles_for_llm(payload, self.max_smiles_rows))
        self._push("user",
                   f"tool_result: {json.dumps(view, ensure_ascii=False, default=str)}", t0)

    def _bound_direction_flip(self, prop: str, now: str) -> str | None:
        try:
            prev: set = set()
            for m in self.messages[self._turn_start:]:
                if m.get("role") != "assistant":
                    continue
                text = "".join(c.get("text", "") for c in m.get("content", []))
                call = parsing.parse_tool_use(text, lift_hoisted=True)
                if not call or call.get("name") not in ("search_molecules", "aggregate_molecules"):
                    continue
                kinds: set = set()
                for pf in ((call.get("input") or {}).get("property_filters") or []):
                    if not isinstance(pf, dict) or not pf.get("property"):
                        continue
                    r = properties.resolve_property(pf["property"]) or {}
                    if (r.get("code") or r.get("derived") or str(pf["property"]).lower()) == prop:
                        kinds.add(_bound_kind(pf.get("op")))
                if kinds:
                    prev.add(_fold_bounds(kinds))
            prev.discard(now)
            if not prev:
                return None
            return (f"Earlier in this turn you had a {'/'.join(sorted(prev))} bound on {prop}; this "
                    f"call has a {now} bound instead. If the earlier one was the stand-in for "
                    f"something the request asked for, dropping it dropped that stand-in.")
        except Exception:
            return None

    def _applied_conditions_text(self, render_idx=None) -> str:
        calls: list[tuple[str, dict, int]] = []
        for off, m in enumerate(self.messages[self._turn_start:]):
            if m.get("role") != "assistant":
                continue
            text = "".join(c.get("text", "") for c in m.get("content", []))
            call = parsing.parse_tool_use(text, lift_hoisted=True)
            if not call:
                continue
            nm = call.get("name")
            if nm in ("search_molecules", "aggregate_molecules"):
                calls.append((nm, call.get("input", {}) or {}, self._turn_start + off))
        if not calls:
            return ""
        chosen = next((c for c in calls if c[2] == render_idx), None) if render_idx is not None else None
        fell_back = chosen is None
        nm, inp, idx = chosen or calls[-1]
        conds = _render_conditions(nm, inp)
        if not conds:
            return ""
        head = "\n\n---\n**Applied conditions (recorded by the harness, not written by the model)**\n"
        if len(calls) > 1:
            pos = next((i for i, c in enumerate(calls) if c[2] == idx), len(calls) - 1) + 1
            head += (f"_Call {pos} of {len(calls)} retrieval calls in this turn"
                     + ("; the results shown above come from this one._\n" if not fell_back
                        else " (the last one; no call returned a rendered result)._\n"))
        body = "".join(f"- {c}\n" for c in conds)
        tail = ("\nThese are the conditions the executed query actually carried. Anything the answer "
                "above claims beyond this list was not applied.\n")
        reason = self._thought_of(idx)
        if reason and reason.strip():
            tail += ("\n_The model's own note when it made this call:_ "
                     + " ".join(reason.split()) + "\n")
        return head + body + tail

    def _finalize(self, reply: str, show_turn: bool, t0=None, render_result=None,
                  render_idx=None) -> str:
        if self.ground_check:
            g = grounding.collect_grounding(self.messages)
            chk = grounding.check_answer(reply, g)
            if not chk["grounded"]:
                if self.ground_retry:
                    note = ("Grounding failed: the following SMILES are not in the search "
                            "results: " + ", ".join(chk["unsupported_smiles"][:10])
                            + ". Rewrite the answer using only molecules that are actually "
                            "present in the results.")
                    self._push("user", note, t0)
                    reply = self._generate()
                    self._push("assistant", reply, t0)
                    chk = grounding.check_answer(reply, grounding.collect_grounding(self.messages))
                if not chk["grounded"]:
                    reply = reply + grounding.warning_text(chk["unsupported_smiles"])
            num_chk = grounding.check_numeric_answer(reply, self._last_aggregate)
            if not num_chk["grounded"]:
                reply = reply + grounding.numeric_warning_text(num_chk["mismatches"])
        if getattr(self, "_last_aggregate_at", -1) >= self._turn_start:
            reply = reply + grounding.approximate_caveat_text(self._last_aggregate)
        if self.applied_conditions:
            reply = reply + self._applied_conditions_text(render_idx)
        idx = len(self.messages) - 1
        raw_answer = "".join(c.get("text", "") for c in self.messages[idx]["content"])
        harness_answer, injected = reply, 0
        full = render_result if render_result is not None else self._last_results
        if self.inject_smiles and full is not None:
            harness_answer, injected = grounding.inject_smiles_column(reply, full)
            if injected == 0:
                gen, gen_n = grounding.render_generated(full, harness_answer)
                if gen:
                    harness_answer += gen
                    injected = gen_n
        self._msg_extra[idx] = {"harness_answer": harness_answer, "raw_answer": raw_answer,
                                "injected": injected}
        if self.ground_check:
            self._msg_extra[idx]["grounded"] = bool(chk["grounded"])
            self._msg_extra[idx]["unsupported_smiles"] = list(chk.get("unsupported_smiles") or [])
        if show_turn:
            print(f"{self._stamp(t0)}[assistant] {harness_answer}\n")
        return harness_answer

    def send(self, text: str) -> str:
        """Run one turn and always release the GPU cache afterwards.

When several conversations reuse one loaded model in sequence, the CUDA caching allocator
never returns memory it has reserved. Each question has a different sequence length and
needs differently shaped blocks, so the reservation grows step by step and never shrinks.
Releasing the cache at the end of a turn keeps that from accumulating.
        """
        try:
            return self._send_impl(text)
        finally:
            try:
                import torch
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass

    def _send_impl(self, text: str) -> str:
        show_log = bool(self.verbose)
        show_turn = (self.verbose == "all")
        self._turn_start = len(self.messages)
        t0 = time.perf_counter()
        if show_turn:
            print(f"{self._stamp(t0)}[user] {text}")
        self._push("user", text, t0)

        self._turn_request = text
        self._forced_final = False
        seen_failed: set[str] = set()
        corrections = 0
        last_render = None
        last_render_idx = None

        for _ in range(self.max_steps):
            reply = self._generate()
            self._push("assistant", reply, t0)
            _call_msg_idx = len(self.messages) - 1
            self._capture_thought(reply)
            if show_log:
                th = self._thought_of(len(self.messages) - 1)
                if th:
                    print(f"{self._stamp(t0)}  [thought]     {th}")

            clar = parsing.parse_clarify(reply)
            call = parsing.parse_tool_use(reply, lift_hoisted=True)

            if self.cot and not self._plan_captured:
                self._plan_captured = True
                if call is None and not clar:
                    plan_idx = len(self.messages) - 1
                    self._plan_msg_idx = plan_idx
                    if reply and reply.strip():
                        self._thoughts[plan_idx] = reply.strip()
                        _emit(self, "plan", text=reply.strip())
                    if show_log:
                        print(f"{self._stamp(t0)}  [plan]        {reply.strip()[:300]}")
                    self._append_tool_result(
                        {"plan_received": True, "_directive": correction.cot_directive()}, t0)
                    continue

            if clar and not call:
                out = clarification.format_clarify(clar)
                if show_turn:
                    print(f"{self._stamp(t0)}[assistant] {out}\n")
                return out

            blank = not str(reply).strip()
            if call is None and (blank or parsing.looks_like_botched_action(reply)):
                if corrections < self.max_corrections:
                    corrections += 1
                    if blank:
                        directive = correction.empty_output_directive()
                        err, tag = "empty_generation", "empty"
                    else:
                        directive = correction.malformed_action_directive()
                        err, tag = "malformed_tool_call", "malformed"
                    if show_log:
                        extra = f"  raw={self._last_empty_raw}" if blank and self._last_empty_raw else ""
                        print(f"{self._stamp(t0)}  [correct:{tag}] {directive}{extra}")
                    self._append_tool_result({"error": err, "_directive": directive}, t0)
                    continue
                if blank:
                    msg = ("(The model produced no output. Please make the question more "
                           "specific, or try again in a moment.)")
                    if show_turn:
                        print(f"{self._stamp(t0)}[assistant] {msg}\n")
                    return msg
                if not self._forced_final:
                    self._forced_final = True
                    if show_log:
                        print(f"{self._stamp(t0)}  [correct:force-final] budget exhausted, forcing a prose answer")
                    self._append_tool_result(
                        {"error": "malformed_tool_call",
                         "_directive": correction.force_final_answer_directive()}, t0)
                    continue
                msg = correction.unrecovered_action_message()
                if show_turn:
                    print(f"{self._stamp(t0)}[assistant] {msg}\n")
                return msg

            if call is None:
                return self._finalize(reply, show_turn, t0, last_render, last_render_idx)

            name, tool_input = call.get("name"), call.get("input", {}) or {}
            key = correction.call_key(name, tool_input)

            if key in seen_failed:
                directive = correction.duplicate_directive()
                if show_log:
                    print(f"{self._stamp(t0)}  [dup-blocked]  {name} -> {directive}")
                self._append_tool_result({"skipped": True, "_directive": directive}, t0)
                continue

            if not tool_input and corrections < self.max_corrections:
                corrections += 1
                directive = correction.empty_tool_input_directive(name)
                if show_log:
                    print(f"{self._stamp(t0)}  [empty-input] {name} -> {directive}")
                self._append_tool_result({"error": "the call carried no arguments",
                                          "_directive": directive}, t0)
                continue

            if show_log:
                print(f"{self._stamp(t0)}  [tool_use]    {name}({json.dumps(tool_input, ensure_ascii=False)})")
            _emit(self, "tool_use", name=name, input=tool_input,
                  thought=self._thoughts.get(len(self.messages) - 1))
            partial: dict = {"columns": [], "rows": []}

            def _on_page(info, _p=partial):
                if not _p["columns"]:
                    _p["columns"] = info.get("columns") or []
                _p["rows"].extend(info.get("rows") or [])
                if show_log:
                    print(f"{self._stamp(t0)}  [tool_page]   {name}: "
                          f"matched {info.get('matched')} / scanned {info.get('scanned')}")
                _rows = info.get("rows") or []
                _emit(self, "page", name=name, matched=info.get("matched"),
                      scanned=info.get("scanned"), batch=len(_rows),
                      columns=info.get("columns") or [],
                      rows=[list(r) for r in _rows[:_UI_ROWS_PER_EVENT]],
                      sample=[{"id": r[0], "smiles": r[1]} for r in _rows[:5]])

            result = run_tool(name, tool_input,
                              harness={"seed": self.seed, "on_page": _on_page,
                                       **(getattr(self, "harness_extra", None) or {})})
            if isinstance(result, dict) and result.get("error") and partial["rows"]:
                result = {**result,
                          "partial_rows_found": len(partial["rows"]),
                          "_directive": (f"The tool failed after already finding "
                                         f"{len(partial['rows'])} matching molecules — the conditions "
                                         "are workable but the run was cut short. Narrow them a little "
                                         "and try again rather than abandoning this approach.")}
                self._partial_rows = partial
            if (isinstance(result, dict) and result.get("status") == "ok"
                    and isinstance(result.get("results"), list) and result["results"]):
                last_render = result
                last_render_idx = _call_msg_idx
                self._last_results = result
                self._results_log.append(result)
            if isinstance(result, dict) and result.get("status") == "ok" and "matched" in result:
                self._last_aggregate = result
                self._last_aggregate_at = len(self.messages)
            if (not partial["rows"] and isinstance(result, dict) and result.get("status") == "ok"
                    and isinstance(result.get("results"), list) and result["results"]
                    and isinstance(result["results"][0], dict)):
                _rs = result["results"][:_UI_ROWS_PER_EVENT]
                _cols = list(_rs[0].keys())
                _emit(self, "page", name=name, final=True,
                      matched=len(result["results"]), scanned=None, batch=len(_rs),
                      columns=_cols, rows=[[r.get(c) for c in _cols] for r in _rs],
                      sample=[{"id": r.get("id"), "smiles": r.get("smiles")} for r in _rs[:5]])
            if show_log:
                preview = json.dumps(result, ensure_ascii=False, default=str)
                print(f"{self._stamp(t0)}  [tool_result] {preview[:500]}{'...' if len(preview) > 500 else ''}")
            if isinstance(result, dict):
                _emit(self, "tool_result", name=name, status=result.get("status"),
                      rowcount=result.get("rowcount"), matched=result.get("matched"),
                      exact=result.get("exact"), method=result.get("method"),
                      completeness=result.get("completeness"),
                      error=result.get("error"),
                      warnings=(result.get("warnings") or [])[:3],
                      results=(result.get("results") or [])[:8], sql=result.get("sql"))

            if isinstance(result, dict) and name in ("search_molecules", "aggregate_molecules"):
                _audit = []
                _contra = _contradictory_elements_only(tool_input)
                if _contra:
                    _audit.append(_contra)
                if _audit:
                    result = {**result, "warnings": list(result.get("warnings") or []) + _audit}
            cls = correction.classify(name, tool_input, result)
            payload = dict(result) if isinstance(result, dict) else {"result": result}
            _mm = _derivation_vs_call(self._thoughts.get(len(self.messages) - 1, ""), name, tool_input)
            if _mm:
                payload["warnings"] = list(payload.get("warnings") or []) + [
                    "[derivation vs call] You worked the condition out, then sent something else: "
                    + _mm + ". Decide which one is right and resend; do not leave the two "
                    "disagreeing. If the formula you sent is the correct one, say so in your answer."]

            if cls["outcome"] == "ok":
                _req = getattr(self, "_turn_request", "")
                miss = _missing_requested_properties(_req, name, tool_input)
                _els = _unrestricted_linker_elements(
                    getattr(self, "_turn_request", ""), name, tool_input)
                if _els:
                    payload["warnings"] = list(payload.get("warnings") or []) + [
                        "[unrestricted linker vs request] The user's request names "
                        + "/".join(_els)
                        + " while this linker leaves the atoms between unrestricted (any element). "
                        "If the request means the groups are that many atoms of that element apart, "
                        "rebuild it with atom=\"<element>\" (or use path_filters with elements=[...]). "
                        "Otherwise you MUST NOT state in your answer that the matches are that many "
                        "carbons/atoms of that element apart - the query did not check it."]
                if miss:
                    payload["warnings"] = list(payload.get("warnings") or []) + [
                        "[requested condition missing] The user's request mentions "
                        + ", ".join(sorted(miss))
                        + " but this search had no condition on it. A sort is not a condition — "
                        "if you meant 'low X' / 'highly soluble', use a qualitative op in "
                        "property_filters (op=\"low\"/\"high\") together with your own number in 'value'. "
                        "If you deliberately left it out, say so in your answer."]
                extra = _unrequested_properties(_req, name, tool_input)
                if extra:
                    _facts = []
                    for _k in sorted(extra):
                        _facts.append(_BOUND_SENTENCE[extra[_k]].format(p=_k))
                        _flip = self._bound_direction_flip(_k, extra[_k])
                        if _flip:
                            _facts.append(_flip)
                    payload["warnings"] = list(payload.get("warnings") or []) + [
                        "[unrequested condition] This search puts a condition on "
                        + ", ".join(sorted(extra))
                        + " but the user's request does not mention it. " + " ".join(_facts)
                        + " Decide which of these it is and act accordingly: (a) it stands in for a "
                        "requirement these tools cannot express - keep it, and in your answer name "
                        "what was asked, name what you applied instead, and state plainly that the "
                        "two are not equivalent; (b) it is not standing in for anything the user "
                        "asked for - drop it, do not narrow the search beyond the request. Either "
                        "way, do NOT present it as the requested condition itself: it is not, and "
                        "your answer must leave the user able to see the difference."]
                smiss = _missing_requested_structures(_req, name, tool_input)
                if smiss:
                    payload["warnings"] = list(payload.get("warnings") or []) + [
                        "[requested condition missing] The user's request names "
                        + ", ".join(smiss)
                        + " but this search has no structure condition covering it. If what the "
                        "request names is a COMPOUND CLASS rather than a single functional group, do "
                        "not hand-build it from elements_only or one SMARTS: call "
                        "build_substructure_query(mode=\"compound_class\", ...) — its own spec lists "
                        "the class names it accepts — and put the structure_filters it returns in "
                        "as-is. They come back OR-ed, so several series are covered in one call, and "
                        "leaving any named one out silently drops that part of the request. "
                        "If you deliberately left it out, say so in your answer."]

            if cls["outcome"] != "ok":
                seen_failed.add(key)
                corrections += 1
                directive = cls["directive"]
                if corrections > self.max_corrections:
                    directive = correction.exhausted_directive()
                payload["_directive"] = directive
                if show_log:
                    print(f"{self._stamp(t0)}  [correct:{cls['outcome']}] {directive}")
            self._append_tool_result(payload, t0)

        if not self._forced_final:
            self._forced_final = True
            if show_log:
                print(f"{self._stamp(t0)}  [correct:step-budget] tool-call limit reached, "
                      f"forcing a prose answer from what we have")
            self._append_tool_result(
                {"error": "step_budget_exhausted",
                 "_directive": correction.step_budget_final_directive(len(self._results_log))}, t0)
            reply = self._generate()
            self._push("assistant", reply, t0)
            if reply and reply.strip() and parsing.parse_tool_use(reply, lift_hoisted=True) is None:
                out = reply.strip()
                self._capture_thought(out)
                if show_turn:
                    print(f"{self._stamp(t0)}[assistant] {out}\n")
                return out
        msg = "(Exceeded the maximum number of tool calls. Please split the conditions and try again.)"
        if show_turn:
            print(f"{self._stamp(t0)}[assistant] {msg}\n")
        return msg
