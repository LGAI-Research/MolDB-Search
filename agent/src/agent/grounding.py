"""Deterministic grounding checks against hallucination. No extra model call.

Every SMILES the final answer quotes is compared with what actually appeared in a tool_result
(a search hit or a resolved name) or in the user's own question. A molecule invented by the
model is caught without asking the model anything.

The default is to attach a warning, not to block, and false positives are kept down by only
considering tokens that really look like a structure: containing =, #, [], () or a ring
digit, parsed by RDKit, and at least three atoms.

The check runs even when nothing is known to compare against, so an answer given after name
resolution failed outright is still checked. SMILES the user supplied in the question are
collected as known structures, so quoting one of those back is not reported.
"""

from __future__ import annotations

import json
import random
import re

from rdkit import Chem, RDLogger

from ..domain import prediction_model as _PM
from ..domain import properties as _P

RDLogger.DisableLog("rdApp.*")

_TOKEN_RE = re.compile(r"[A-Za-z0-9@+\-\[\]\(\)=#%/\\]{4,}")
_STRUCT_CHARS = set("=#[]()")


def _canon(smi: str):
    try:
        m = Chem.MolFromSmiles(smi)
        return Chem.MolToSmiles(m) if m is not None else None
    except Exception:
        return None


def collect_grounding(messages) -> dict:
    """Collect the canonical SMILES and ids that actually occurred, from the tool results so far
and from the user's own question.

A structure the user supplied in the question ("what is the melting point of CCO?") may be
quoted back in the answer even if no tool result ever returned it, so the question text is
scanned the same way the tool results are.
    """
    smiles: set[str] = set()
    ids: set[str] = set()
    for m in messages:
        if m.get("role") != "user":
            continue
        text = "".join(c.get("text", "") for c in m.get("content", []))
        if text.startswith("tool_result:"):
            payload = text[len("tool_result:"):].strip()
            try:
                obj = json.loads(payload)
            except Exception:
                continue
            _harvest(obj, smiles, ids)
        else:
            smiles |= _extract_smiles(text)
    return {"smiles": smiles, "ids": ids}


def _harvest(obj: dict, smiles: set, ids: set) -> None:
    if not isinstance(obj, dict):
        return
    # search_molecules: {"results": [{"id":..., "smiles":...}, ...]}
    for r in (obj.get("results") or []):
        if not isinstance(r, dict):
            continue
        s = r.get("smiles")
        if s:
            c = _canon(s)
            if c:
                smiles.add(c)
        i = r.get("id")
        if i is not None:
            ids.add(str(i))
    # resolve_molecule_name: {"smiles":...}
    s = obj.get("smiles")
    if s:
        c = _canon(s)
        if c:
            smiles.add(c)
    src = obj.get("input")
    if isinstance(src, str) and src:
        c = _canon(src)
        if c:
            smiles.add(c)


def _looks_like_smiles(tok: str) -> bool:
    if any(ch in _STRUCT_CHARS for ch in tok):
        return True
    return any(ch.isdigit() for ch in tok) and any(ch.isalpha() for ch in tok)


def _extract_smiles(text: str) -> set[str]:
    out: set[str] = set()
    for tok in _TOKEN_RE.findall(text or ""):
        if not _looks_like_smiles(tok):
            continue
        m = Chem.MolFromSmiles(tok)
        if m is None or m.GetNumAtoms() < 3:
            continue
        out.add(Chem.MolToSmiles(m))
    return out


def check_answer(answer: str, grounding: dict) -> dict:
    """Find the SMILES candidates in the answer text and report those not present in the grounding.

Returns {grounded: bool, unsupported_smiles: [token, ...]}, the tokens being as they were
written in the answer. With nothing known to compare against, every candidate in the answer
is reported as unsupported.
    """
    known = grounding.get("smiles") or set()
    unsupported = []
    checked = 0
    seen = set()
    for tok in _TOKEN_RE.findall(answer or ""):
        if tok in seen:
            continue
        seen.add(tok)
        if not _looks_like_smiles(tok):
            continue
        m = Chem.MolFromSmiles(tok)
        if m is None or m.GetNumAtoms() < 3:
            continue
        checked += 1
        c = Chem.MolToSmiles(m)
        if c not in known:
            unsupported.append(tok)
    return {"grounded": not unsupported, "unsupported_smiles": unsupported, "checked": checked}


def warning_text(unsupported: list) -> str:
    joined = ", ".join(unsupported[:10])
    return ("\n\n⚠️ [grounding check] The following SMILES are not in the search results and cannot be trusted"
            f" (the model may have made them up): {joined}")


_NUM_RE = re.compile(r"[-+]?\d[\d,]*\.?\d*(?:[eE][-+]?\d+)?")


def _numbers_in_text(text: str) -> list:
    out = []
    for m in _NUM_RE.finditer(text or ""):
        try:
            out.append(float(m.group().replace(",", "")))
        except ValueError:
            continue
    return out


def _agg_truth(last_aggregate: dict) -> dict:
    if not isinstance(last_aggregate, dict) or last_aggregate.get("status") != "ok":
        return {}
    if last_aggregate.get("exact") is False:
        return {}
    if "matched" not in last_aggregate:
        return {}
    if last_aggregate.get("count_only"):
        return {"count": float(last_aggregate["matched"])}
    requested = last_aggregate.get("requested_stats")
    if not requested:
        return {}
    truth = {}
    for stat in requested:
        key = "stddev" if stat == "std" else stat
        v = last_aggregate.get(key)
        if v is not None:
            truth[stat] = float(v)
    return truth


def check_numeric_answer(answer: str, last_aggregate: dict | None) -> dict:
    """Check that the answer states the values the last aggregate_molecules call returned.

Nothing is checked, and grounded is True, where there is no aggregate result or where the
model did not name the statistics it wanted, since then it is not clear which number the
question asked for. The tolerance is an absolute 0.5 for counts (integer rounding) and
otherwise the larger of 5 percent relative and 0.5 absolute.

Returns {grounded: bool, mismatches: [{stat, truth}, ...]}.
    """
    truth = _agg_truth(last_aggregate)
    if not truth:
        return {"grounded": True, "mismatches": []}
    nums = _numbers_in_text(answer)
    mismatches = []
    for stat, val in truth.items():
        tol = 0.5 if stat == "count" else max(abs(val) * 0.05, 0.5)
        if not any(abs(n - val) <= tol for n in nums):
            mismatches.append({"stat": stat, "truth": val})
    return {"grounded": not mismatches, "mismatches": mismatches}


def _fmt_num(v: float) -> str:
    if v == int(v):
        return str(int(v))
    return f"{v:.4g}"


_APPROX_METHOD_NOTE = {
    "planner_estimate": "the database's own row-count estimate, not an exact count",
    "sample": "computed on a random sample of the database, not on every matching molecule",
    "streamed_exact": "based only on the molecules examined before the time budget ran out",
}


def approximate_caveat_text(last_aggregate: dict | None) -> str:
    """Caveat text for an aggregate that came from an estimate or a sample, else an empty string."""
    if not isinstance(last_aggregate, dict):
        return ""
    if last_aggregate.get("exact") is not False:
        return ""
    if last_aggregate.get("status") not in ("ok", "too_broad"):
        return ""
    how = _APPROX_METHOD_NOTE.get(last_aggregate.get("method"), "not an exact figure")
    matched = last_aggregate.get("matched")
    scale_note = ""
    if isinstance(matched, (int, float)) and matched:
        scale_note = f" About {int(matched):,} molecules match the conditions."
    return ("\n\n⚠️ [approximate] The database is too large to count or aggregate every matching molecule "
            f"here, so the figure(s) above are approximate — {how}.{scale_note}")


def numeric_warning_text(mismatches: list) -> str:
    parts = ", ".join(f"{m['stat']}={_fmt_num(m['truth'])}" for m in mismatches)
    return ("\n\n⚠️ [numeric grounding check] The tool result computed the following, but no matching "
            f"number appears in this answer (a stated number may be wrong — the correct value is shown "
            f"here): {parts}")


_INT_RE = re.compile(r"\d+")


def _md_cells(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def _is_table_sep(line: str) -> bool:
    cells = _md_cells(line)
    return bool(cells) and all(re.fullmatch(r":?-{1,}:?", c or "") for c in cells)


def _cell_id(cell: str, known: set) -> str | None:
    for tok in _INT_RE.findall(cell or ""):
        if tok in known:
            return tok
    return None


def inject_smiles_column(reply: str, result: dict) -> tuple[str, int]:
    """Add a SMILES column to the markdown tables in the answer, matched by id.

The id column is the one whose values match the result ids most often, rather than the one
whose header looks like an id: a row-number column headed "no." must not be mistaken for a
database id. A table with no matching column, or one that already has a SMILES column, is
left alone. Only matched rows are filled; an unmatched row is left blank rather than guessed.

Returns (answer, number of SMILES cells filled); with nothing to inject, the answer is
returned unchanged.
    """
    rows_data = (result or {}).get("results") or []
    id2smiles: dict[str, str] = {}
    for r in rows_data:
        if isinstance(r, dict) and r.get("id") is not None and r.get("smiles"):
            id2smiles[str(r["id"])] = r["smiles"]
    if not id2smiles or not reply:
        return reply, 0
    known = set(id2smiles)

    lines = reply.split("\n")
    out: list[str] = []
    i, n, injected = 0, len(lines), 0
    while i < n:
        if "|" in lines[i] and i + 1 < n and _is_table_sep(lines[i + 1]):
            header = _md_cells(lines[i])
            ncol = len(header)
            j = i + 2
            data: list[list[str]] = []
            while j < n and "|" in lines[j] and lines[j].strip():
                data.append(_md_cells(lines[j]))
                j += 1
            has_smiles = any(re.search(r"smiles", h or "", re.I) for h in header)
            best_c, best_hits = -1, 0
            for c in range(ncol):
                hits = sum(1 for row in data if c < len(row) and _cell_id(row[c], known))
                if hits > best_hits:
                    best_c, best_hits = c, hits
            if not has_smiles and best_c >= 0 and best_hits > 0:
                out.append("| " + " | ".join(header + ["SMILES"]) + " |")
                out.append("| " + " | ".join(["---"] * (ncol + 1)) + " |")
                for row in data:
                    idv = _cell_id(row[best_c], known) if best_c < len(row) else None
                    smi = id2smiles.get(idv) if idv else None
                    padded = (row + [""] * ncol)[:ncol]
                    out.append("| " + " | ".join(padded + [f"{smi}" if smi else ""]) + " |")
                    if smi:
                        injected += 1
                i = j
                continue
        out.append(lines[i])
        i += 1
    return "\n".join(out), injected


def render_generated(result: dict, reply: str = "") -> tuple[str, int]:
    """Render the SMILES of a generation result (transform_molecule) as a deterministic list.

Returns (text to append, number of SMILES).

A generated molecule has no database id, so the id-matched injection used for search results
cannot reach it; the harness appends its SMILES instead.

Applies to results that carry a smiles but no id and are marked as generated. If the answer
already contains all of them, ("", 0) is returned so they are not listed twice.
    """
    if not isinstance(result, dict):
        return "", 0
    rows = [r for r in (result.get("results") or []) if isinstance(r, dict)]
    smi_rows = [r for r in rows if r.get("smiles") and r.get("id") is None]
    if not smi_rows:
        return "", 0
    is_generation = result.get("replaced") is not None or any(r.get("to") for r in smi_rows)
    if not is_generation:
        return "", 0
    if all(r["smiles"] in (reply or "") for r in smi_rows):
        return "", 0
    lines = ["", "", "**Generated SMILES** (edited and validated virtual structures · may not actually exist in the DB):"]
    for r in smi_rows:
        label = r.get("to") or ""
        lines.append(f"- {(str(label) + ': ') if label else ''}`{r['smiles']}`")
    return "\n".join(lines), len(smi_rows)


_RENDER_SKIP = {"inchikey", "cid", "cas_id", "similarity"}
RESULT_STYLES = ("columns", "table", "blocks")


def _fmt_val(v) -> str:
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return f"{v:.4g}"
    return str(v)


def _unit_of(code: str, units: dict | None = None):
    if units and code in units:
        return units[code]
    return _P.display_unit((_P.PROPERTIES.get(code) or {}).get("db_unit"))


def _col_header(c: str, units: dict | None = None) -> str:
    u = _unit_of(c, units)
    return f"{c}({u})" if u else c


def _cell(r: dict, c: str) -> str:
    v = r.get(c)
    return "" if v is None else _fmt_val(v)


def _prop_inline(r: dict, c: str, units: dict | None = None):
    v = r.get(c)
    if v is None:
        return None
    u = _unit_of(c, units)
    return f"{c} {_fmt_val(v)}{(' ' + u) if u else ''}"


def _title(total: int) -> str:
    return f"### Result list — {total} total · predicted values ({_PM.prediction_model_name()})"


def _more_note(total: int, shown_n: int, max_rows: int) -> str:
    if total > shown_n:
        return f"\n… and {total - shown_n} more (display limit {max_rows}). Narrow further or adjust the limit."
    return ""


def _render_columns(shown, extra_cols, total, max_rows, units=None) -> str:
    numw = max(2, len(str(len(shown))))
    idw = max([len("ID")] + [len(str(r.get("id", ""))) for r in shown])
    out = [_title(total), "─" * 46]
    if not extra_cols:
        out.append(f"{'#':>{numw}}  {'ID':<{idw}}  SMILES")
        for i, r in enumerate(shown, 1):
            out.append(f"{i:>{numw}}  {str(r.get('id', '')):<{idw}}  {r.get('smiles', '')}")
    else:
        colw = {c: max([len(_col_header(c, units))] + [len(_cell(r, c)) for r in shown]) for c in extra_cols}
        head = f"{'#':>{numw}}  {'ID':<{idw}}  " + "  ".join(f"{_col_header(c, units):>{colw[c]}}" for c in extra_cols)
        out.append(head)
        for i, r in enumerate(shown, 1):
            out.append(f"{i:>{numw}}  {str(r.get('id', '')):<{idw}}  "
                       + "  ".join(f"{_cell(r, c):>{colw[c]}}" for c in extra_cols))
            if r.get("smiles"):
                out.append(f"{'':>{numw}}  └ {r['smiles']}")
    note = _more_note(total, len(shown), max_rows)
    return "\n".join(out) + note


def _render_table(shown, extra_cols, total, max_rows, units=None) -> str:
    headers = ["#", "ID"] + [_col_header(c, units) for c in extra_cols] + ["SMILES"]
    right = {"#", "ID"} | {_col_header(c, units) for c in extra_cols}
    out = [_title(total), ""]
    out.append("| " + " | ".join(headers) + " |")
    out.append("|" + "|".join("--:" if h in right else "---" for h in headers) + "|")
    for i, r in enumerate(shown, 1):
        cells = ([str(i), str(r.get("id", ""))]
                 + [_cell(r, c) for c in extra_cols]
                 + [f"`{r['smiles']}`" if r.get("smiles") else ""])
        out.append("| " + " | ".join(cells) + " |")
    note = _more_note(total, len(shown), max_rows)
    return "\n".join(out) + note


def _render_blocks(shown, extra_cols, total, max_rows, units=None) -> str:
    out = [_title(total), ""]
    for i, r in enumerate(shown, 1):
        head = f"[{i}] ID {r.get('id', '')}"
        props = [p for c in extra_cols if (p := _prop_inline(r, c, units)) is not None]
        if props:
            head += "  ·  " + "  ·  ".join(props)
        out.append(head)
        if r.get("smiles"):
            out.append(f"    {r['smiles']}")
    note = _more_note(total, len(shown), max_rows)
    return "\n".join(out) + note


_RENDERERS = {"columns": _render_columns, "table": _render_table, "blocks": _render_blocks}


def render_results(result, style: str | None = None, max_rows: int = 50) -> str:
    """Render the results of a tool_result as an exact, deterministic list.

The harness writes the SMILES and property values straight from the result, so a long
structure is never retyped by the model.

style is 'columns', 'table', 'blocks' or 'random' (the default, also used for None), which
picks one of the three per call. Applies to a result with status 'ok' whose results are
[{id, smiles, ...}] - search_molecules, lookup_molecule, check_molecules_exist. Returns ''
when there is nothing to render.
    """
    if not isinstance(result, dict) or result.get("status") not in ("ok", None):
        return ""
    rows = result.get("results")
    if not isinstance(rows, list) or not rows:
        return ""
    rows = [r for r in rows if isinstance(r, dict)]
    if not rows or not any(("smiles" in r or "id" in r) for r in rows):
        return ""

    extra_cols: list[str] = []
    for r in rows:
        for k in r:
            if k in ("id", "smiles") or k in _RENDER_SKIP or str(k).endswith("_std"):
                continue
            if k not in extra_cols:
                extra_cols.append(k)

    total = len(rows)
    shown = rows[:max_rows]

    units = result.get("units") or {}
    style = (style or "random").lower()
    if style == "random":
        style = random.choice(RESULT_STYLES)
    renderer = _RENDERERS.get(style, _render_columns)
    return "\n\n" + renderer(shown, extra_cols, total, max_rows, units)
