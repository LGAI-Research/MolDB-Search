"""Reference configuration: the model is used as a tool-call parser, in a single pass.

Information parity holds by construction: the prompt is not rewritten but obtained from the
agent's own builder, and the tool vocabulary is not restricted. One thing differs -- there is
no loop. The model answers once and that is the end of the turn.

The prompt is built without the up-front plan, because that mode instructs the first reply to
be a prose plan and to contain no tool call, which in a single pass would mean no tool call
is ever made.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

# This configuration reads its property and functional-group catalogues from the agent
# package, which sits at <root>/agent.
AGENT_ROOT = Path(__file__).resolve().parents[3] / "agent"
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from src.agent import parsing                      # noqa: E402
from src.agent.chat import (_strip_harness_only,      # noqa: E402
                            _truncate_smiles_for_llm)
from src.agent.model import load_model             # noqa: E402
from src.domain.llm_input import max_smiles_rows    # noqa: E402
TOOLS_ROOT = Path(__file__).resolve().parents[1]      # the folder that holds reftools/
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))
from reftools.tools import run_tool, tool_specs     # noqa: E402
from reftools.prompt import build_system_prompt   # noqa: E402

UNPARSEABLE = "unparseable"
NOT_A_SEARCH = "not_a_search"
EXECUTED = "executed"

RETRIEVAL_TOOLS = frozenset({"search_molecules", "aggregate_molecules", "lookup_molecule",
                             "check_molecules_exist", "transform_molecule"})

_STAT_SPELLINGS = {"std": ("stddev", "stddev_samp", "stddev_pop"),
                   "mean": ("avg",), "median": ("percentile_cont",)}

_STAT_ALIASES = {"count": "count", "mean": "mean", "avg": "mean", "average": "mean",
                 "median": "median", "min": "min", "max": "max", "std": "std", "stdev": "std"}


def make_pipe(model_cfg: dict) -> Any:
    """Load the same backbone as the agent, through the same loader; the backbone is a fixed condition."""
    return load_model(
        model_id=model_cfg.get("model_id", "google/gemma-4-E4B-it"),
        revision=model_cfg.get("revision"),
        offline=bool(model_cfg.get("offline", False)),
        quantize=model_cfg.get("quantize"),
        cuda_devices=model_cfg.get("cuda_devices"),
        backend=model_cfg.get("backend", "local"),
        api_base=model_cfg.get("api_base"),
        api_key=model_cfg.get("api_key"),
    )


def build_prompt() -> str:
    """The agent's full system prompt, built without the up-front plan."""
    return build_system_prompt(tool_specs(), cot=False)


def _molecule_ids(result: dict) -> list:
    if not isinstance(result, dict):
        return []
    for key in ("results", "molecules", "rows"):
        rows = result.get(key)
        if not isinstance(rows, list):
            continue
        ids = []
        for r in rows:
            if isinstance(r, dict):
                v = r.get("id", r.get("molecule_id"))
                if v is not None:
                    ids.append(v)
            elif isinstance(r, (list, tuple)) and r:
                ids.append(r[0])
        return ids
    return []


def _reported_values(result: dict, tool_name: str | None) -> dict:
    out: dict = {}
    if not isinstance(result, dict) or tool_name != "aggregate_molecules":
        return out
    for s in (result.get("requested_stats") or []):
        name = str(s).strip().lower()
        key = _STAT_ALIASES.get(name)
        if not key:
            continue
        v = None
        for cand in (name, key, *_STAT_SPELLINGS.get(key, ())):
            x = result.get(cand)
            if isinstance(x, (int, float)):
                v = x
                break
        if v is not None:
            out[key] = v
    m = result.get("matched")
    if isinstance(m, int) and "count" not in out:
        out["count"] = m
    return out


def answer_once(pipe, system_prompt: str, question: str, *,
                max_new_tokens: int = 2048, seed: int | None = None,
                max_results: int | None = None) -> dict:
    """One forward pass: reply, parse the tool call, execute it, collect ids.

Returns the outcome, the ids, the answer, the reasoning, the tool name and input, the SQL,
the total found, any values, and the error if there was one.
    """
    messages = [
        {"role": "system", "content": [{"type": "text", "text": system_prompt}]},
        {"role": "user", "content": [{"type": "text", "text": question}]},
    ]
    out = pipe(text=messages, generate_kwargs={"max_new_tokens": int(max_new_tokens),
                                               "do_sample": False})
    try:
        reply = out[0]["generated_text"][-1]
        text = reply["content"] if isinstance(reply, dict) else str(reply)
        if isinstance(text, list):
            text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
    except Exception as e:                              # noqa: BLE001
        return {"outcome": UNPARSEABLE, "returned_ids": [], "answer": "", "reasoning": "",
                "error": f"could not read model output: {type(e).__name__}: {e}"}

    base = {"answer": text, "reasoning": "", "returned_ids": [], "values": {},
            "tool_name": None, "tool_input": None, "sql": None, "total_found": None,
            "completeness": None, "error": ""}
    try:
        thought = parsing.parse_thought(text) if hasattr(parsing, "parse_thought") else None
    except Exception:                                   # noqa: BLE001
        thought = None
    if thought:
        base["reasoning"] = thought

    call = parsing.parse_tool_use(text)
    if not call or not call.get("name"):
        return {**base, "outcome": UNPARSEABLE}

    name = call.get("name")
    tool_input = call.get("input", {}) or {}
    base["tool_name"], base["tool_input"] = name, tool_input

    harness: dict = {}
    if seed is not None:
        harness["seed"] = seed
    if max_results is not None:
        harness["max_results"] = int(max_results)
    try:
        result = run_tool(name, tool_input, harness=harness or None)
    except Exception as e:                              # noqa: BLE001
        return {**base, "outcome": EXECUTED,
                "error": f"{type(e).__name__}: {e}"}

    ids = _molecule_ids(result)
    base["sql"] = result.get("sql") if isinstance(result, dict) else None
    if isinstance(result, dict):
        tf = result.get("total_found", result.get("rowcount"))
        if isinstance(tf, int):
            base["total_found"] = tf
        base["values"] = _reported_values(result, name)
        if result.get("status") and result["status"] != "ok":
            base["error"] = f"tool status={result['status']}"
    outcome = EXECUTED if name in RETRIEVAL_TOOLS else NOT_A_SEARCH
    return {**base, "outcome": outcome, "returned_ids": ids}


def answer_multi(pipe, system_prompt: str, question: str, *, max_turns: int = 6,
                 max_new_tokens: int = 2048, seed: int | None = None,
                 max_results: int | None = None) -> dict:
    """Multi-turn variant in the act-then-observe shape. There is no correction loop.

It differs from the single pass in the turn budget and nothing else: same backbone, same
system prompt, same tool vocabulary, same compiler, same view of the observation. The only
difference is that the model may answer again after seeing a tool result.
    """
    messages = [
        {"role": "system", "content": [{"type": "text", "text": system_prompt}]},
        {"role": "user", "content": [{"type": "text", "text": question}]},
    ]
    base = {"answer": "", "reasoning": "", "returned_ids": [], "values": {},
            "tool_name": None, "tool_input": None, "sql": None, "total_found": None,
            "completeness": None, "error": "", "turns": 0, "calls": [], "trace": []}
    saw_retrieval = False
    saw_any_call = False
    harness: dict = {}
    if seed is not None:
        harness["seed"] = seed
    if max_results is not None:
        harness["max_results"] = int(max_results)

    for turn in range(1, int(max_turns) + 1):
        base["turns"] = turn
        out = pipe(text=messages, generate_kwargs={"max_new_tokens": int(max_new_tokens),
                                                   "do_sample": False})
        try:
            reply = out[0]["generated_text"][-1]
            text = reply["content"] if isinstance(reply, dict) else str(reply)
            if isinstance(text, list):
                text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
        except Exception as e:                          # noqa: BLE001
            base["error"] = f"could not read model output: {type(e).__name__}: {e}"
            break

        base["answer"] = text
        if not base["reasoning"]:
            try:
                t = parsing.parse_thought(text) if hasattr(parsing, "parse_thought") else None
                if t:
                    base["reasoning"] = t
            except Exception:                           # noqa: BLE001
                pass
        messages.append({"role": "assistant", "content": [{"type": "text", "text": text}]})

        call = parsing.parse_tool_use(text)
        if not call or not call.get("name"):
            break

        saw_any_call = True
        name = call.get("name")
        tool_input = call.get("input", {}) or {}
        base["calls"].append(name)
        base["tool_name"], base["tool_input"] = name, tool_input
        base["trace"].append({"turn": turn, "tool": name, "input": tool_input})

        try:
            result = run_tool(name, tool_input, harness=harness or None)
        except Exception as e:                          # noqa: BLE001
            result = {"status": "error", "error": f"{type(e).__name__}: {e}"}

        if name in RETRIEVAL_TOOLS:
            ids = _molecule_ids(result)
            if ids or not saw_retrieval:
                base["returned_ids"] = ids
            saw_retrieval = True
            if isinstance(result, dict):
                if isinstance(result.get("completeness"), dict):
                    base["completeness"] = result["completeness"]
                    base["trace"][-1]["completeness"] = result["completeness"]
                base["sql"] = result.get("sql") or base["sql"]
                tf = result.get("total_found", result.get("rowcount"))
                if isinstance(tf, int):
                    base["total_found"] = tf
                vals = _reported_values(result, name)
                if vals:
                    base["values"] = vals
                if result.get("status") and result["status"] != "ok":
                    base["error"] = f"tool status={result['status']}"

        view = result
        try:
            view = _truncate_smiles_for_llm(_strip_harness_only(result), max_smiles_rows(),
                                            directives=False)
        except Exception:                               # noqa: BLE001
            pass
        messages.append({"role": "user", "content": [{"type": "text", "text":
                        "tool_result:\n" + json.dumps(view, ensure_ascii=False, default=str)}]})

    if saw_retrieval:
        outcome = EXECUTED
    elif saw_any_call:
        outcome = NOT_A_SEARCH
    else:
        outcome = UNPARSEABLE
    return {**base, "outcome": outcome}


def env_db_config(db_config) -> None:
    """Point the tools at the benchmark database through the environment, stated explicitly even though the harness sets the same values."""
    if db_config:
        os.environ["MOLDB_CONFIG"] = str(db_config)


__all__ = ["answer_once", "answer_multi", "build_prompt", "make_pipe", "env_db_config",
           "UNPARSEABLE", "NOT_A_SEARCH", "EXECUTED"]
