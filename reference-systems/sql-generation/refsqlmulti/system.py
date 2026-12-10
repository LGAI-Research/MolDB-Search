"""Reference configuration: the model writes SQL directly, in a single pass.

The question, the schema and the instruction to write SQL go in; one SELECT comes back and
is executed as it stands. There is no retry and no correction.

Two failure classes are reported. `unparseable` means no executable statement could be
obtained -- no SELECT or WITH was found in the reply, the read-only guard refused it, or the
database rejected its syntax. The other is a statement that ran but returned nothing useful.
Keeping them apart matters, because they fail for different reasons.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

# This configuration reads its property and functional-group catalogues from the agent
# package, which sits at <root>/agent.
AGENT_ROOT = Path(__file__).resolve().parents[3] / "agent"
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from src.agent.model import load_model              # noqa: E402
from src.domain import db                           # noqa: E402
from src.domain.llm_input import max_smiles_rows    # noqa: E402

from . import schema                                # noqa: E402

UNPARSEABLE = "unparseable"
EXECUTED = "executed"

MAX_ROWS = 100_000
_ID_COLS = ("id", "molecule_id", "m.id", "mid")

_AGG_TO_STAT = (("count(", "count"), ("avg(", "mean"), ("percentile_cont", "median"),
                ("min(", "min"), ("max(", "max"), ("stddev", "std"))


def make_pipe(model_cfg: dict) -> Any:
    """Load the same backbone through the same loader as the other configurations; the backbone is a fixed condition."""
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


def build_prompt(multi_step: bool = False) -> str:
    """With multi_step a termination block is appended; otherwise this is byte-identical to the single-pass prompt."""
    return schema.build_prompt(multi_step=multi_step)



_SQL_VERBS = re.compile(
    r"^\(*\s*(select|with|insert|update|delete|drop|alter|create|truncate|grant|revoke|copy|"
    r"merge|call|do|vacuum|analyze|reindex|refresh|comment|set|reset|begin|commit|rollback|"
    r"savepoint|listen|notify|prepare|execute|declare|fetch|lock|cluster|import|explain)\b",
    re.I)


def _split_statements(text: str) -> list[str]:
    out: list[str] = []
    buf: list[str] = []
    in_quote = False
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if not in_quote and c == "-" and i + 1 < n and text[i + 1] == "-":
            j = text.find("\n", i)
            j = n if j < 0 else j
            buf.append(text[i:j])
            i = j
            continue
        if not in_quote and c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            buf.append(text[i:j])
            i = j
            continue
        if c == "'":
            if in_quote and i + 1 < n and text[i + 1] == "'":
                buf.append("''")
                i += 2
                continue
            in_quote = not in_quote
            buf.append(c)
        elif c == ";" and not in_quote:
            out.append("".join(buf))
            buf = []
        else:
            buf.append(c)
        i += 1
    out.append("".join(buf))
    return out


def extract_sql(text: str, strict_start: bool = False) -> tuple[str | None, str]:
    """Take the one statement to execute out of the reply, returning it, or None with the reason.

The reason travels with the failure so that the classification can be justified in the
report: "no SELECT was found" and "several statements were given" are different failures,
and merging them makes them indistinguishable afterwards.

Surrounding prose is tolerated; several statements are not, because choosing one of them
would mean the harness, not the model, decided what to run.
    """
    if not text or not str(text).strip():
        return None, "empty reply"
    t = str(text)
    fence = re.search(r"```(?:sql)?\s*(.+?)```", t, re.S | re.I)
    if fence:
        t = fence.group(1)
    parts = _split_statements(t)
    pat = r"^\s*(with|select)\b" if strict_start else r"\b(with|select)\b"
    flags = re.I | (re.M if strict_start else 0)
    hit = next((i for i, p in enumerate(parts) if re.search(pat, p, flags)), None)
    if hit is None:
        return None, "no SELECT/WITH in the reply"
    for i, p in enumerate(parts):
        if i != hit and _SQL_VERBS.match(p.strip()):
            verb = _SQL_VERBS.match(p.strip()).group(1).upper()
            return None, f"more than one statement (a second one starts with {verb})"
    m = re.search(pat, parts[hit], flags)
    stmt = parts[hit][m.start():].strip()
    return (stmt, "") if stmt else (None, "empty statement")


def _stat_name(sql: str) -> str | None:
    low = sql.lower()
    for needle, stat in _AGG_TO_STAT:
        if needle in low:
            return stat
    return None


def _ids_from(columns: list, rows: list) -> list:
    if not columns:
        return []
    lower = [str(c).strip().lower() for c in columns]
    idx = next((i for i, c in enumerate(lower) if c in _ID_COLS), None)
    if idx is None:
        return []
    out = []
    for r in rows:
        try:
            v = r[idx]
        except Exception:                      # noqa: BLE001
            continue
        if v is not None:
            out.append(v)
    return out


_COL_TO_STAT = {"min": "min", "max": "max", "avg": "mean", "mean": "mean",
                "percentile_cont": "median", "median": "median",
                "stddev": "std", "stddev_samp": "std", "stddev_pop": "std", "std": "std",
                "count": "count"}


def _stats_from(columns: list, rows: list) -> dict:
    if len(rows) != 1 or not columns:
        return {}
    out: dict = {}
    for i, c in enumerate(columns):
        key = _COL_TO_STAT.get(str(c).strip().lower())
        if not key:
            continue
        try:
            v = rows[0][i]
        except Exception:                      # noqa: BLE001
            continue
        if isinstance(v, (int, float)):
            out[key] = float(v)
    return out


def _scalar_from(columns: list, rows: list) -> float | None:
    if len(rows) != 1 or len(columns) != 1:
        return None
    v = rows[0][0]
    return float(v) if isinstance(v, (int, float)) else None


def answer_once(pipe, system_prompt: str, question: str, *,
                max_new_tokens: int = 2048, timeout_ms: int = 60_000,
                db_config=None) -> dict:
    """One forward pass: reply, extract SQL, execute read-only, collect ids and values."""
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
    except Exception as e:                     # noqa: BLE001
        return {"outcome": UNPARSEABLE, "returned_ids": [], "answer": "", "sql": None,
                "values": {}, "rowcount": None,
                "error": f"could not read model output: {type(e).__name__}: {e}"}

    base = {"answer": text, "returned_ids": [], "sql": None, "values": {},
            "rowcount": None, "error": ""}
    sql, why = extract_sql(text)
    if not sql:
        return {**base, "outcome": UNPARSEABLE, "error": why}
    base["sql"] = sql

    try:
        res = db.run_select(sql, conn=None, config_path=db_config,
                            timeout_ms=int(timeout_ms), max_rows=MAX_ROWS)
    except Exception as e:                     # noqa: BLE001
        return {**base, "outcome": UNPARSEABLE, "error": f"{type(e).__name__}: {e}"}

    cols, rows = res.get("columns") or [], res.get("rows") or []
    base["rowcount"] = res.get("rowcount")
    base["returned_ids"] = _ids_from(cols, rows)
    stats = _stats_from(cols, rows)
    if not stats:
        scalar = _scalar_from(cols, rows)
        if scalar is not None:
            stat = _stat_name(sql)
            if stat:
                stats = {stat: scalar}
    if stats:
        base["values"] = stats
    if res.get("truncated"):
        base["error"] = f"result truncated at {MAX_ROWS} rows"
    return {**base, "outcome": EXECUTED}


def answer_multi(pipe, system_prompt: str, question: str, *, max_turns: int = 12,
                 max_new_tokens: int = 2048, timeout_ms: int = 60_000,
                 db_config=None) -> dict:
    """Multi-step variant: write a query, look at its result, write again. There is no correction
loop.

It differs from the single pass in the step budget and nothing else: same backbone, same
system prompt with no tool information, same execution contract, same read-only guard. The
only difference is that the model may rewrite its query after seeing a result.
    """
    messages = [
        {"role": "system", "content": [{"type": "text", "text": system_prompt}]},
        {"role": "user", "content": [{"type": "text", "text": question}]},
    ]
    base = {"answer": "", "returned_ids": [], "sql": None, "values": {}, "rowcount": None,
            "error": "", "turns": 0, "queries": []}
    saw_exec = False
    try:
        show_rows = max_smiles_rows()
    except Exception:                                   # noqa: BLE001
        show_rows = 20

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
        messages.append({"role": "assistant", "content": [{"type": "text", "text": text}]})

        sql, why = extract_sql(text, strict_start=True)
        if not sql:
            break
        base["queries"].append(sql)
        base["sql"] = sql

        try:
            res = db.run_select(sql, conn=None, config_path=db_config,
                                timeout_ms=int(timeout_ms), max_rows=MAX_ROWS)
        except Exception as e:                          # noqa: BLE001
            obs = {"error": f"{type(e).__name__}: {e}"}
            base["error"] = obs["error"]
            messages.append({"role": "user", "content": [{"type": "text", "text":
                            "query_result:\n" + json.dumps(obs, ensure_ascii=False,
                                                           default=str)}]})
            continue

        saw_exec = True
        base["error"] = ""
        cols, rows = res.get("columns") or [], res.get("rows") or []
        base["rowcount"] = res.get("rowcount")
        ids = _ids_from(cols, rows)
        if ids or not base["returned_ids"]:
            base["returned_ids"] = ids
        stats = _stats_from(cols, rows)
        if not stats:
            scalar = _scalar_from(cols, rows)
            if scalar is not None:
                stat = _stat_name(sql)
                if stat:
                    stats = {stat: scalar}
        if stats:
            base["values"] = stats
        if res.get("truncated"):
            base["error"] = f"result truncated at {MAX_ROWS} rows"

        obs = {"columns": cols, "rows": [list(r) for r in rows[:show_rows]],
               "rowcount": res.get("rowcount"), "shown_to_you": min(len(rows), show_rows)}
        if res.get("truncated"):
            obs["truncated_at"] = MAX_ROWS
        messages.append({"role": "user", "content": [{"type": "text", "text":
                        "query_result:\n" + json.dumps(obs, ensure_ascii=False,
                                                       default=str)}]})

    outcome = EXECUTED if saw_exec else UNPARSEABLE
    return {**base, "outcome": outcome}


def env_db_config(db_config) -> None:
    if db_config:
        os.environ["MOLDB_CONFIG"] = str(db_config)


__all__ = ["answer_once", "answer_multi", "build_prompt", "extract_sql", "make_pipe", "env_db_config",
           "UNPARSEABLE", "EXECUTED", "MAX_ROWS"]
