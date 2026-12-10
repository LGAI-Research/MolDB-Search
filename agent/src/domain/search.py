"""Core search: a structured spec is compiled into read-only SQL and executed.

The model turns natural language into a structured spec; this module compiles that spec into
SQL. Unit conversion, cartridge syntax, index usage and the safety limits (LIMIT, statement
timeout) are all decided here in code rather than by the model.

Values are bound as parameters and column names come only from a controlled dictionary, so
a spec cannot inject SQL.

The table is large enough that index choice decides whether a query returns at all:
property filters use the dense btree indexes, substructure containment uses the mol GiST
index, and similarity uses the fingerprint GiST index. A negated substructure cannot use an
index, so a spec that has one is steered towards combining it with a condition that can, and
carries a warning if it does not.
"""

from __future__ import annotations

import atexit as _atexit
from functools import lru_cache
from typing import Any

import psycopg

from . import (appconfig, db, dimensions, naming, prediction_model, properties, sanity, scale, streaming,
               structure, units)

_DEFAULT_MAX_RESULTS = 20
CANDIDATE_POOL = 10000

SIMILARITY_THRESHOLD_FLOOR = 0.2


def _clamp_similarity_threshold(raw: float) -> tuple[float, bool]:
    if raw < SIMILARITY_THRESHOLD_FLOOR:
        return SIMILARITY_THRESHOLD_FLOOR, True
    return raw, False


def default_limit() -> int:
    """How many rows the harness secures when the user names no number.

This is not a ceiling on the SQL itself; it is how much the harness collects quickly. It can
be raised into the thousands for exploratory work.
    """
    try:
        n = int(appconfig.get("search", "max_results", _DEFAULT_MAX_RESULTS))
    except (TypeError, ValueError):
        return _DEFAULT_MAX_RESULTS
    return max(1, n)


_DEFAULT_POST_FILTER_WORKERS = 24
_DEFAULT_POST_FILTER_MIN_ROWS = 512


def post_filter_workers() -> int:
    """How many worker processes share the post-filter judgement; one or fewer runs serially.

The smaller of the configured value and the machine's core count is used, so a machine that
is also serving a model is not taken over entirely.
    """
    import os
    try:
        n = int(appconfig.get("search", "post_filter_workers", _DEFAULT_POST_FILTER_WORKERS))
    except (TypeError, ValueError):
        n = _DEFAULT_POST_FILTER_WORKERS
    return max(1, min(n, os.cpu_count() or 1))


def post_filter_min_rows() -> int:
    """Batches smaller than this are judged serially, because the cost of handing work to another
process exceeds what parallelism saves.
    """
    try:
        return max(1, int(appconfig.get("search", "post_filter_min_rows",
                                        _DEFAULT_POST_FILTER_MIN_ROWS)))
    except (TypeError, ValueError):
        return _DEFAULT_POST_FILTER_MIN_ROWS


def absolute_limit() -> int:
    """The harness's hard ceiling. A configured maximum larger than the database layer's default
row limit raises the ceiling to match, so a deliberately large setting is not silently
capped.
    """
    return max(db.DEFAULT_MAX_ROWS, default_limit())

_OPS = {
    "ge": ">=", "gte": ">=", ">=": ">=",
    "le": "<=", "lte": "<=", "<=": "<=",
    "gt": ">", ">": ">",
    "lt": "<", "<": "<",
    "eq": "=", "=": "=", "==": "=",
}
_LOWER_OPS = ("ge", "gte", ">=", "gt", ">")

PREDICTED_CAVEAT = (f"All property values are predictions from an AI model ({prediction_model.prediction_model_name()}). "
                    "*_std is the prediction uncertainty; the more a value is an outlier in the distribution, the lower its reliability may be.")


class SearchError(ValueError):
    pass


_ACTIONABLE_NO_COND_PREFIXES = ("[invalid SMARTS]", "[unknown functional group]",
                                "[element composition error]", "[isotope]", "[structure filter]",
                                "[invalid expression]", "[formula unit]")


def _no_conditions_error(warnings: list, base: str) -> SearchError:
    actionable = [w for w in (warnings or []) if any(w.startswith(p) for p in _ACTIONABLE_NO_COND_PREFIXES)]
    if actionable:
        return SearchError(base + " The condition(s) you provided did not compile, so none were left: "
                           + " | ".join(actionable))
    return SearchError(base)


def _apply_op(col_expr: str, op: str, value, value2) -> tuple[str, list]:
    if op == "between":
        if value is None or value2 is None:
            raise SearchError("between requires both value and value2.")
        lo, hi = sorted([value, value2])
        return f"{col_expr} BETWEEN %s AND %s", [lo, hi]
    sql_op = _OPS.get(str(op).lower())
    if sql_op is None:
        raise SearchError(f"Unsupported operator: {op}")
    if value is None:
        raise SearchError(f"Operator {op} requires value.")
    return f"{col_expr} {sql_op} %s", [value]


def resolve_qualitative_filters(spec: dict, config_path=None, conn=None) -> tuple[dict, list, list]:
    """Turn a qualitative operator (low, high, very_low, very_high) into its comparison.

The word fixes the direction only -- low and very_low become `le`, high and very_high become
`ge` -- and the number must come with the request. A qualitative filter carrying no value is
removed with a warning rather than given an invented threshold, which lets the model supply a
number and call again or put the question back to the user.

Returns the rewritten spec together with notes and warnings; a spec with no qualitative
operator is returned unchanged.
    """
    pfs = spec.get("property_filters") or []
    if not any(isinstance(pf, dict) and properties.qualitative_level(pf.get("op")) for pf in pfs):
        return spec, [], []
    notes: list[str] = []
    warnings: list[str] = []
    out: list[dict] = []
    for pf in pfs:
        level = properties.qualitative_level(pf.get("op")) if isinstance(pf, dict) else None
        if not level:
            out.append(pf)
            continue
        _dir = properties._qualitative_config(level)
        _rp = properties.resolve_property(pf.get("property"))
        _code = _rp.get("code") or _rp.get("derived")
        if not _code:
            raise SearchError(f"[unsupported property] {pf.get('property')}: "
                              + (_rp.get("reason") or "not one of the stored columns."))
        r = {"op": _dir["op"], "code": _code}
        new = {k: v for k, v in pf.items() if k not in ("op", "value", "value2", "unit", "unit2")}
        new["op"] = r["op"]
        if pf.get("value") is not None:
            new["value"] = pf["value"]
            for k in ("unit", "unit2", "value2"):
                if pf.get(k) is not None:
                    new[k] = pf[k]
            notes.append(f"{r['code']}: '{pf.get('op')}' read as {r['op']} with the value you supplied "
                         f"({pf['value']}{pf.get('unit') or ''}), not the distribution percentile.")
        else:
            warnings.append(f"[qualitative threshold] {pf.get('property')} '{pf.get('op')}' has no "
                            f"numeric value; no threshold is invented for you. Supply a number.")
            continue
        bias = properties.size_bias_note(r["code"], "asc" if r["op"] == "le" else "desc",
                                         context="threshold")
        if bias:
            warnings.append(bias)
        out.append(new)
    new_spec = dict(spec)
    new_spec["property_filters"] = out
    return new_spec, notes, warnings




def _numeric_restriction(spec: dict) -> tuple[str, list]:
    clauses: list[str] = []
    params: list = []
    for pf in (spec.get("property_filters") or []):
        if not isinstance(pf, dict) or properties.qualitative_level(pf.get("op")):
            continue
        try:
            r = _compile_property_filter(pf)
        except Exception:
            continue
        if r.get("clause") and not r.get("derived_pending"):
            clauses.append(r["clause"])
            params.extend(r["params"])
    return " AND ".join(clauses), params


def _property_landscape(conn, code: str, where_sql: str, params: list,
                        timeout_ms: int = 10_000) -> dict | None:
    col = properties.sql_column(code)
    if not col:
        return None
    where = f" WHERE {where_sql}" if where_sql else ""
    expr = (f"count(*), min(d.{col}), "
            f"percentile_cont(0.10) WITHIN GROUP (ORDER BY d.{col}), "
            f"percentile_cont(0.50) WITHIN GROUP (ORDER BY d.{col}), "
            f"percentile_cont(0.90) WITHIN GROUP (ORDER BY d.{col}), "
            f"max(d.{col})")
    def _run(sample: str | None):
        frm = f"molecule_properties_dense d {sample}" if sample else "molecule_properties_dense d"
        try:
            with conn.cursor() as cur:
                cur.execute(f"SET statement_timeout = {int(timeout_ms)};")
                cur.execute(f"SELECT {expr} FROM {frm}{where}", params or None)
                return cur.fetchone()
        except Exception:                     # noqa: BLE001
            try:
                conn.rollback()
            except Exception:                 # noqa: BLE001
                pass
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
            except Exception:                 # noqa: BLE001
                pass
            return None

    row = _run("TABLESAMPLE BERNOULLI(2) REPEATABLE(42)")
    if row and row[0]:
        n = int(row[0]) * 50
        out = {"n": n, "min": row[1], "p10": row[2], "p50": row[3], "p90": row[4],
               "max": row[5], "exact": False}
        if n <= 50_000:
            ex = _run(None)
            if ex and ex[0]:
                out = {"n": int(ex[0]), "min": ex[1], "p10": ex[2], "p50": ex[3],
                       "p90": ex[4], "max": ex[5], "exact": True}
        return out
    ex = _run(None)
    if ex and ex[0]:
        return {"n": int(ex[0]), "min": ex[1], "p10": ex[2], "p50": ex[3],
                "p90": ex[4], "max": ex[5], "exact": True}
    return None


def _reject_qualitative_expr(spec: dict) -> None:
    for pf in (spec.get("property_filters") or []):
        if not isinstance(pf, dict) or not pf.get("expr"):
            continue
        if properties.qualitative_level(pf.get("op")):
            raise SearchError(
                f"[formula with qualitative op] The filter on '{pf.get('expr')}' carries "
                f"op=\"{pf.get('op')}\". A formula condition takes a threshold YOU chose: "
                "qualitative ops (low/high/very_low/very_high) do not apply to 'expr'. Decide "
                "the number from what the requested use needs, then send it with a numeric op "
                "(ge/le/gt/lt/between) and that value.")


def _qualitative_pending(spec: dict, quals: list[dict], config_path=None,
                         timeout_ms: int = db.DEFAULT_TIMEOUT_MS) -> dict:
    conn = None
    lines: list[str] = []
    notes: list[str] = []
    try:
        conn = db.get_connection(config_path=config_path, timeout_ms=timeout_ms)
        where_sql, params = _numeric_restriction(spec)
        for pf in quals:
            r = properties.resolve_property(pf.get("property"))
            code = r.get("code") or r.get("derived")
            if not code:
                raise SearchError(f"[unsupported property] {pf.get('property')}: "
                                  + (r.get("reason") or "not one of the stored columns."))
                continue
            human = properties.human_name(code)
            disp = properties.display_unit(properties.db_unit(code)) or ""
            land = _property_landscape(conn, code, where_sql, params)
            if not land:
                lines.append(f"{human}: '{pf.get('op')}' needs a numeric threshold "
                             f"(this DB has no distribution data to describe its range).")
                continue
            basis = ("measured exactly over" if land["exact"] else "estimated from a 2% sample of")
            lines.append(
                f"{human}: you asked for '{pf.get('op')}' but gave no number, so nothing could be "
                f"filtered. Decide the threshold yourself from what the stated use requires, and "
                f"pass it as a numeric value. For reference, among the {land['n']:,} molecules that "
                f"satisfy your OTHER conditions this property spans "
                f"{land['min']:.6g} to {land['max']:.6g}{disp} "
                f"(10th pct {land['p10']:.6g}, median {land['p50']:.6g}, 90th pct {land['p90']:.6g}; "
                f"{basis} that set).")
    except SearchError:
        raise
    except Exception as e:
        if not lines:
            lines.append(f"A numeric threshold is required for the qualitative condition(s); the "
                         f"database could not be consulted for their range ({type(e).__name__}).")
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:                 # noqa: BLE001
                pass
    notes.append(
        "These ranges describe THIS DATABASE's contents, not a random sample of chemical space and "
        "not the set of materials suitable for the stated use. A position in this distribution is "
        "NOT a physical statement: for many properties the great majority of this database already "
        "satisfies what a chemist would call 'low' or 'high', so a cutoff taken from the "
        "distribution has to descend far past the physically meaningful range before it becomes "
        "selective - and it lands where no established material exists. On size-correlated "
        "properties such a cutoff also acts as a molecular-weight filter rather than as the "
        "property it names. Set the threshold from the application, then use these ranges only to "
        "sanity-check that your value is not off by orders of magnitude or in the wrong unit.")
    return {"status": "qualitative_pending", "columns": [], "rows": [], "rowcount": 0,
            "truncated": False, "reasons": lines, "notes": notes, "warnings": [],
            "caveat": PREDICTED_CAVEAT, "sql": None, "params": []}



def _compile_property_filter(pf: dict, t_ref: float | None = None) -> dict:
    out: dict[str, Any] = {"clause": None, "params": [], "notes": [], "warnings": [],
                           "prop_col": None, "need_dense": False, "derived_pending": None,
                           "select_extra": [], "display_unit": None, "need_mol": False}
    if pf.get("expr"):
        if pf.get("property"):
            out["warnings"].append("[expression] give either 'property' or 'expr', not both; "
                                   "'property' was ignored.")
        pe = properties.parse_expression(pf["expr"])
        if pe["status"] != "ok":
            raise SearchError(
                f"[invalid expression] {pf['expr']}: {pe['reason']}. A formula is arithmetic "
                "(+ - * / ** and parentheses) over these terms and nothing else -- "
                "the property codes listed under '## Supported properties'; the structural "
                "counts " + ", ".join(sorted(properties.EXPR_STRUCT_TERMS)) + "; the constants "
                + ", ".join(sorted(properties.EXPR_CONSTANTS)) + "; the functions "
                + ", ".join(sorted(properties.EXPR_FUNCTIONS)) + ". A single stored property "
                "with no arithmetic goes in this same item as 'property' instead of 'expr'. "
                "How many times a functional group or a SMARTS pattern occurs is NOT a formula "
                "term -- that is count_filters. If what you need is none of these, this database "
                "cannot express it: report it in your answer as a requirement you could not "
                "apply, and do NOT put a different condition in its place.")
        out["need_dense"] = True
        out["need_mol"] = bool(pe.get("needs_mol"))
        alias = '"' + pe["normalized"][:60].replace('"', "") + '"'

        try:
            dim = dimensions.analyze(pe["normalized"])
        except dimensions.DimError as de:
            raise SearchError(
                f"[formula unit] {pe['normalized']}: {de}. The harness works out what unit a "
                "formula produces so that it can place your threshold; it could not do that "
                "here. Rewrite the formula over the stored columns, or state the condition "
                "differently.") from de
        _vals = {"value": pf.get("value"), "value2": pf.get("value2")}
        _unit = (pf.get("unit") or "").strip()
        _conv = None
        if _unit and dim.get("scaling_literals"):
            _ls = ", ".join(f"{x:g}" for x in dim["scaling_literals"])
            raise SearchError(
                f"[formula unit] {pe['normalized']} multiplies or divides by {_ls}. When you send "
                "a 'unit' with the threshold, the formula must be the raw columns only: the "
                "harness works out what unit they produce and converts your threshold for you, so "
                "a conversion factor inside the formula would be applied twice. Either drop the "
                f"constant and keep unit='{_unit}', or drop 'unit' and give the value in the "
                "formula's own numbers.")
        _sql_expr = pe["sql"]
        _shown_unit = dim["unit"]
        if _unit:
            try:
                _conv = dimensions.threshold_in_formula_units(_vals["value"], _unit, dim) \
                    if _vals["value"] is not None else None
                _c2 = dimensions.threshold_in_formula_units(
                    _vals["value2"], (pf.get("unit2") or _unit).strip(), dim) \
                    if _vals["value2"] is not None else None
            except dimensions.DimError as de:
                raise SearchError(
                    f"[formula unit] the threshold you gave is in '{_unit}' but "
                    f"{pe['normalized']} produces {dim['unit']}: {de}. Give the threshold in a "
                    "unit of the same quantity, or fix the formula.")
            _f = (_conv or _c2 or {}).get("factor", 1.0)
            _offset = any(c and c.get("from_unit") == "C" and "span" not in str(c.get("formula_unit"))
                          for c in (_conv, _c2))
            if _offset or abs(_f - 1.0) < 1e-15:
                if _conv:
                    _vals["value"] = _conv["value"]
                if _c2:
                    _vals["value2"] = _c2["value"]
                _shown_unit = dim["unit"]
            else:
                _sql_expr = f"(({pe['sql']}) / {_f!r})"
                _shown_unit = _unit
        clause, ps = _apply_op(f"({_sql_expr})", pf.get("op"), _vals["value"], _vals["value2"])
        out["clause"], out["params"] = clause, ps
        out["select_extra"] = [f"({_sql_expr}) AS {alias}"]
        _cols = ", ".join(f"{u['code']} in {u['unit'] or 'no unit'}" for u in pe["used"])
        if _unit:
            out["notes"].append(
                f"Formula condition: {pe['normalized']} -- each column enters in the unit it is "
                f"stored in ({_cols}). The harness "
                f"did the unit work for you: the condition was applied as "
                f"{_vals['value']} {_shown_unit}, and the computed value shown for each molecule "
                f"is in {_shown_unit} too, so you can quote it in your answer as it stands. Do NOT "
                f"put unit conversions into the formula -- give the raw columns and state the "
                f"threshold in the unit the request used.")
        else:
            out["notes"].append(
                f"Formula condition: {pe['normalized']} -- each column enters in the unit it is "
                f"stored in ({_cols}), so the formula is a dimensionless quantity. "
                f"{pf.get('value')} was used as given, and the computed value shown for each "
                f"molecule is on the same scale.")
        out["warnings"].append("[formula] a computed expression cannot use an index, so it is faster "
                               "when combined with other selective conditions.")
        return out
    r = properties.resolve_property(pf.get("property"))
    if r["status"] == "derived":
        expr = properties.derived_sql_expr(r["derived"], t_ref=t_ref)
        if expr:
            out["need_dense"] = True
            out["select_extra"] = [f"({expr}) AS {r['derived']}"]
            value, value2, unit = pf.get("value"), pf.get("value2"), pf.get("unit")
            if unit and str(unit).strip().lower() not in ("", str(r["unit"]).lower()):
                out["notes"].append(f"{r['derived']} is not subject to unit conversion -> unit '{unit}' ignored")
            clause, ps = _apply_op(f"({expr})", pf.get("op"), value, value2)
            out["clause"], out["params"] = clause, ps
            out["notes"].append(f"Derived property calculation: {r['derived']} = {r['formula']} [{r['unit']}]")
            if properties.DERIVED.get(r["derived"], {}).get("temp_dependent"):
                resolved_t = t_ref if t_ref is not None else properties.DERIVED[r["derived"]].get("default_temp", 25.0)
                out["notes"].append(f"{r['derived']}: phase resolved per molecule (its own mp/bp) at a "
                                    f"{resolved_t}°C reference temperature -- pass a top-level 'temperature' "
                                    "to use a different one.")
            out["warnings"].append(f"[derived property] {r['derived']} is a computed expression ({r['formula']}) so it does "
                                   "not use an index. It is faster when combined with other selective conditions.")
            return out
        out["derived_pending"] = {"property": pf.get("property"), "name": r["name"],
                                  "unit": r["unit"], "formula": r["formula"], "base": r["base"]}
        out["warnings"].append(f"[derived property] {pf.get('property')} = {r['formula']} (formula undefined)")
        return out
    if r["status"] == "unsupported":
        raise SearchError(f"[unsupported property] {pf.get('property')}: {r.get('reason')}")
    if r["status"] != "ok":
        out["warnings"].append(f"[unknown property] {pf.get('property')} (check with get_property_info)")
        return out
    code, col = r["code"], r["column"]
    out["need_dense"] = True
    out["prop_col"] = code
    value, value2, unit = pf.get("value"), pf.get("value2"), pf.get("unit")
    unit2 = pf.get("unit2") or unit
    if unit or unit2:
        if r.get("quantity"):
            disp = properties.display_unit(r["db_unit"])
            v0, v20 = value, value2
            lo_changed = hi_changed = False
            un = un2 = None
            try:
                if unit:
                    nv = units.convert_to(value, unit, r["db_unit"])
                    un, lo_changed, value = units.normalize_unit(unit), nv["changed"], nv["value"]
            except units.UnitError as e:
                out["warnings"].append(f"[unit conversion] {code} unit conversion failed ({unit}): {e}")
                return out
            if value2 is not None and unit2:
                try:
                    nv2 = units.convert_to(value2, unit2, r["db_unit"])
                    un2, hi_changed, value2 = units.normalize_unit(unit2), nv2["changed"], nv2["value"]
                except units.UnitError as e:
                    out["warnings"].append(f"[unit conversion] {code} unit conversion failed ({unit2}): {e}")
                    return out
            if value2 is not None:
                if lo_changed or hi_changed:
                    lo_v, hi_v = sorted((value, value2))
                    lo_v0, hi_v0 = (v0, v20) if value <= value2 else (v20, v0)
                    lo_un, hi_un = (un, un2) if value <= value2 else (un2, un)
                    out["notes"].append(f"{code}: {lo_v0}{lo_un or disp}~{hi_v0}{hi_un or disp} -> "
                                        f"{lo_v:.4g}~{hi_v:.4g}{disp}")
                if un and un == un2:
                    out["display_unit"] = un
            else:
                if lo_changed:
                    out["notes"].append(f"{code}: {v0}{un} -> {value:.4g}{disp}")
                    out["display_unit"] = un
        else:
            out["notes"].append(f"{code} is not subject to unit conversion -> unit '{unit or unit2}' ignored")
    clause, ps = _apply_op(f"d.{col}", pf.get("op"), value, value2)
    out["clause"], out["params"] = clause, ps
    return out


_KNOWN_SF_KEYS = frozenset({"present", "smarts", "group", "smiles", "elements_only", "isotope", "element", "or_tag"})
_COUNT_LIKE_KEYS = frozenset({"element", "op", "value", "value2", "feature", "count"})


def _compile_structure_filter(sf: dict, exact_or_tags: set | None = None,
                              allow_anchor: bool = True) -> dict:
    out: dict[str, Any] = {"clause": None, "params": [], "notes": [], "warnings": [],
                           "prop_col": None, "need_dense": False}
    present = sf.get("present", True)

    unknown = set(sf) - _KNOWN_SF_KEYS
    if unknown:
        if unknown & _COUNT_LIKE_KEYS:
            out["warnings"].append(
                f"[ignored keys] structure_filters does not support {sorted(unknown)}, so they were ignored. "
                "If this is a 'count' condition, use count_filters=[{smarts|element|feature, op, value}].")
        else:
            out["warnings"].append(
                f"[ignored keys] structure_filters ignored unsupported keys {sorted(unknown)}.")

    if sf.get("elements_only"):
        if sf.get("present", True):
            out["elements_only"] = list(sf["elements_only"])
        fb = structure.elements_only(sf["elements_only"])
        if fb["status"] != "ok":
            out["warnings"].append(f"[element composition error] {fb.get('reason')}")
            return out
        # `present` is honoured here as it is for every other structure_filters key. false is the
        # boolean inverse ("at least one atom outside this list is present"); for
        # "excludes/requires one specific element" the `element` key is the right one.
        if present:
            out["clause"] = "NOT (m.mol @> %s::qmol)"
            out["params"] = [fb["forbidden_smarts"]]
            out["notes"].append(f"Element composition restricted: composed only of {','.join(sf['elements_only'])}")
            out["warnings"].append("[element composition condition] This is a negative (exclusion) substructure "
                                   "condition, so it cannot use an index and may be slow (use together with property "
                                   "conditions when possible).")
        else:
            out["clause"] = "m.mol @> %s::qmol"
            out["params"] = [fb["forbidden_smarts"]]
            out["notes"].append(f"NOT restricted to only {','.join(sf['elements_only'])} "
                                "(i.e. at least one atom outside this list is present)")
            out["warnings"].append("[element composition condition] elements_only with present=false is an "
                                   "unusual condition — if the intent was 'excludes/requires one specific "
                                   "element', use the `element` key instead, not elements_only.")
        return out

    smarts = sf.get("smarts")
    dense_col = None
    if not smarts and isinstance(sf.get("isotope"), dict):
        iso = sf["isotope"]
        if isinstance(iso, dict):
            r = structure.isotope_smarts(iso.get("element"), iso.get("mass"))
        else:
            r = {"status": "error", "reason": "isotope must be in {element, mass} form."}
        if r["status"] != "ok":
            out["warnings"].append(f"[isotope] {r.get('reason')}")
            return out
        smarts = r["smarts"]
        out["notes"].append(f"Isotope {r['element']}-{r['mass']} -> {smarts}")
    # A single element resolves straight to an [#Z] SMARTS, the same anchor count_filters uses
    # (structure.allowed_atomic_nums), then falls through the normal present-aware clause below.
    if not smarts and sf.get("element"):
        smarts = structure.element_smarts(sf["element"])
        if not smarts:
            out["warnings"].append(f"[unknown element] {sf['element']!r} is not a recognized element symbol.")
            return out
        out["notes"].append(f"Element {sf['element']} -> {smarts}")
    exact_group = None
    if not smarts and sf.get("group"):
        rg = structure.resolve_group(sf["group"])
        if rg["status"] != "ok":
            cands = rg.get("candidates") or []
            suffix = (f" Did you mean one of: {', '.join(cands)}? Retry with one of these, "
                     "or specify SMARTS directly." if cands else " (specify SMARTS directly)")
            out["warnings"].append(f"[unknown functional group] {sf.get('group')}.{suffix}")
            return out
        smarts = rg["smarts"]
        dense_col = rg.get("dense_col")
        tag = sf.get("or_tag")
        if rg.get("exact_judgement") and (not tag or tag in (exact_or_tags or set())):
            exact_group = rg["group"]
        if not allow_anchor and rg.get("exact_judgement"):
            out["approx_group"] = rg["group"]
        out["notes"].append(f"[functional group] '{sf['group']}' -> SMARTS {smarts}")

    if not smarts and sf.get("smiles"):
        out["warnings"].append(
            f"[specific SMILES condition] '{sf['smiles']}' is not a search condition. To check whether a "
            f"specific molecule is in the DB, use check_molecules_exist (multiple) or lookup_molecule (single).")
        return out

    if not smarts:
        out["warnings"].append("[structure filter] group or smarts is required.")
        return out

    if dense_col:
        out["need_dense"] = True
        dc = properties.sql_column(dense_col)
        out["clause"] = f"d.{dc} > 0" if present else f"d.{dc} = 0"
        out["notes"].append(f"{sf.get('group')} {'included' if present else 'excluded'} -> using dense column {dense_col}")
        return out

    v = structure.validate_smarts(smarts)
    if not v["valid"]:
        out["warnings"].append(f"[invalid SMARTS] {smarts}: {v.get('reason')}")
        return out
    if present:
        anchor = smarts
        if exact_group and allow_anchor:
            anchor = structure.anchor_smarts(exact_group, smarts)
            out["exact_group"] = exact_group
            if anchor != smarts:
                out["notes"].append(f"'{exact_group}': broad SQL anchor + exact AccFG check "
                                    "(the narrow pattern would miss real matches)")
        out["clause"] = "m.mol @> %s::qmol"
        out["params"] = [anchor]
    else:
        out["clause"] = "NOT (m.mol @> %s::qmol)"
        out["params"] = [smarts]
        out["warnings"].append(f"A negative (exclusion) substructure cannot use an index and may be slow: {smarts} "
                               f"(use together with property conditions when possible)")
    return out


def _sf_to_count_filter(sf: dict) -> dict | None:
    cf: dict[str, Any] = {"op": sf.get("op"), "value": sf.get("value"), "value2": sf.get("value2")}
    if sf.get("or_tag"):
        cf["or_tag"] = sf["or_tag"]
    if sf.get("smarts"):
        cf["smarts"] = sf["smarts"]
    elif sf.get("element"):
        cf["element"] = sf["element"]
    elif sf.get("feature"):
        cf["feature"] = sf["feature"]
    elif sf.get("group"):
        rg = structure.resolve_group(sf["group"])
        if rg["status"] != "ok":
            return None
        cf["smarts"] = rg["smarts"]
    else:
        return None
    return cf


def _sf_to_display_count(sf: dict) -> dict | None:
    if sf.get("smarts"):
        return {"smarts": sf["smarts"]}
    if sf.get("element"):
        return {"element": sf["element"]}
    if sf.get("feature"):
        return {"feature": sf["feature"]}
    if sf.get("group"):
        rg = structure.resolve_group(sf["group"])
        return {"smarts": rg["smarts"]} if rg["status"] == "ok" else None
    if isinstance(sf.get("isotope"), dict):
        r = structure.isotope_smarts(sf["isotope"].get("element"), sf["isotope"].get("mass"))
        return {"smarts": r["smarts"]} if r["status"] == "ok" else None
    return None


def _dc_key(dc: dict) -> str:
    if dc.get("smarts"):
        return f"sm:{dc['smarts']}"
    if dc.get("element"):
        return f"el:{dc['element']}"
    return f"ft:{dc.get('feature')}"



def _cmp_count(n: int, op: str, value, value2=None) -> bool:
    op = str(op).lower()
    if op == "between":
        lo, hi = sorted([value, value2])
        return lo <= n <= hi
    sql = _OPS.get(op)
    if sql == ">=":
        return n >= value
    if sql == "<=":
        return n <= value
    if sql == ">":
        return n > value
    if sql == "<":
        return n < value
    if sql == "=":
        return n == value
    return False


def _formula_mass_window(count_filters: list[dict], allowed_elements) -> tuple[float, float] | None:
    if not count_filters or not allowed_elements:
        return None
    counts: dict[str, int] = {}
    for cf in count_filters:
        sym = cf.get("element")
        val = cf.get("value")
        if isinstance(val, float) and val.is_integer():
            val = int(val)
        if (not sym or str(cf.get("op") or "").lower() not in ("eq", "=", "==")
                or cf.get("or_tag") or cf.get("value2") is not None
                or not isinstance(val, int) or isinstance(val, bool) or val < 0
                or str(sym).capitalize() in counts):
            return None
        counts[str(sym).capitalize()] = val
    present = {k for k, v in counts.items() if v > 0}
    if present != {str(e).capitalize() for e in allowed_elements}:
        return None
    try:
        from rdkit import Chem
        pt = Chem.GetPeriodicTable()
        mass = sum(pt.GetMostCommonIsotopeMass(sym) * n for sym, n in counts.items() if n)
    except Exception:
        return None
    if mass <= 0:
        return None
    tol = max(0.002, mass * 1e-5)
    return mass - tol, mass + tol


def _eval_counts(smiles: str, count_filters: list[dict]) -> tuple[bool, dict]:
    values: dict[str, int] = {}
    groups: dict[str, list[dict]] = {}
    for cf in count_filters:
        tag = cf.get("or_tag")
        if not tag:
            n = structure.count_of(smiles, cf)
            if n is None:
                return False, values
            if cf.get("_col"):
                values[cf["_col"]] = n
            if not _cmp_count(n, cf["op"], cf.get("value"), cf.get("value2")):
                return False, values
        else:
            groups.setdefault(str(tag), []).append(cf)
    for members in groups.values():
        passed = False
        for cf in members:
            n = structure.count_of(smiles, cf)
            if n is None:
                continue
            if cf.get("_col"):
                values[cf["_col"]] = n
            if _cmp_count(n, cf["op"], cf.get("value"), cf.get("value2")):
                passed = True
        if not passed:
            return False, values
    return True, values


def _eval_display(smiles: str, display_counts: list[dict]) -> dict:
    values: dict = {}
    for dc in display_counts:
        if dc.get("_col"):
            values[dc["_col"]] = structure.count_of(smiles, dc)
    return values


def _describe_count(cf: dict) -> str:
    return structure.count_label(cf)


def _eval_one_path(smiles: str, pf: dict) -> tuple[bool, int | None]:
    r = structure.group_shortest_path(smiles, pf["smarts_a"], pf["smarts_b"], pf.get("elements"),
                                       group_a=pf.get("group_a"), group_b=pf.get("group_b"))
    if r is None:
        return False, None
    if pf.get("elements") and not r["elements_ok"]:
        return False, r["n"]
    return _cmp_count(r["n"], pf["op"], pf.get("value"), pf.get("value2")), r["n"]


def _eval_paths(smiles: str, path_filters: list[dict]) -> tuple[bool, dict]:
    values: dict[str, int] = {}
    groups: dict[str, list[dict]] = {}
    for pf in path_filters:
        tag = pf.get("or_tag")
        if not tag:
            ok, n = _eval_one_path(smiles, pf)
            if n is not None and pf.get("_col"):
                values[pf["_col"]] = n
            if not ok:
                return False, values
        else:
            groups.setdefault(str(tag), []).append(pf)
    for members in groups.values():
        passed = False
        for pf in members:
            ok, n = _eval_one_path(smiles, pf)
            if n is not None and pf.get("_col"):
                values[pf["_col"]] = n
            if ok:
                passed = True
        if not passed:
            return False, values
    return True, values



def compile_search(spec: dict, seed: int | None = None,
                   max_results: int | None = None,
                   formula_anchor: bool = False,
                   structure_in_python: bool = False) -> dict[str, Any]:
    """Compile a spec into SQL together with the parameters and metadata the caller needs.

seed selects determinism. Left as None, a query with no ORDER BY may return different rows
between runs, because the order follows the physical scan. Given an integer, a stable
ORDER BY on the molecule id is appended so the same query always returns the same rows. The
value itself does not affect the result -- it is an on/off switch, and the order is always
ascending by id. It is off by default because that ORDER BY cannot always use an index and
would slow broad queries down.
    """
    where: list[str] = []
    where_params: list = []
    select_extra: list[str] = []
    select_params: list = []
    notes: list[str] = []
    warnings: list[str] = []
    prop_cols: list[str] = []
    display_units: dict[str, str] = {}
    need_dense = False
    derived_pending: list[dict] = []

    def absorb(c: dict, add_clause: bool = True) -> None:
        nonlocal need_dense
        notes.extend(c["notes"])
        warnings.extend(c["warnings"])
        if c.get("derived_pending"):
            derived_pending.append(c["derived_pending"])
        for se in c.get("select_extra", []):
            if se not in select_extra:
                select_extra.append(se)
        if c["prop_col"] and c["prop_col"] not in prop_cols:
            prop_cols.append(c["prop_col"])
        if c["prop_col"] and c.get("display_unit") and c["prop_col"] not in display_units:
            display_units[c["prop_col"]] = c["display_unit"]
        need_dense = need_dense or c["need_dense"]
        if add_clause and c["clause"]:
            where.append(c["clause"])
            where_params.extend(c["params"])

    or_buckets: dict[str, list[tuple[str, list]]] = {}
    or_tag_order: list[str] = []

    def _route(cond: dict, c: dict) -> None:
        tag = cond.get("or_tag")
        if tag:
            tag = str(tag)
            if c["clause"]:
                if tag not in or_buckets:
                    or_buckets[tag] = []
                    or_tag_order.append(tag)
                or_buckets[tag].append((c["clause"], c["params"]))
            absorb(c, add_clause=False)
        else:
            absorb(c)

    t_ref = spec.get("temperature")
    for pf in spec.get("property_filters", []) or []:
        _route(pf, _compile_property_filter(pf, t_ref=t_ref))

    display_counts: list[dict] = []

    def _add_display(cond: dict) -> None:
        dc = _sf_to_display_count(cond)
        if dc is not None:
            display_counts.append(dc)

    routed_counts: list[dict] = []
    exact_groups: list[str] = []
    exact_or_groups: list[list[str]] = []
    only_elements: list[str] = []
    droppable_structures: list[str] = []
    python_structures: list[str] = []
    python_or_structures: list[list[str]] = []
    droppable_or_structures: list[str] = []
    or_smarts_members: dict[str, list[str]] = {}
    or_all_smarts: dict[str, bool] = {}

    _tag_ok: dict[str, bool] = {}
    for _sf in (spec.get("structure_filters", []) or []):
        _tag = _sf.get("or_tag")
        if not _tag:
            continue
        _ok = False
        if _sf.get("group") and _sf.get("present", True) and "op" not in _sf:
            _rg = structure.resolve_group(_sf["group"])
            _ok = _rg.get("status") == "ok" and bool(_rg.get("exact_judgement"))
        _tag_ok[_tag] = _tag_ok.get(_tag, True) and _ok
    for _pf in (spec.get("property_filters", []) or []):
        if _pf.get("or_tag"):
            _tag_ok[_pf["or_tag"]] = False
            or_all_smarts[_pf["or_tag"]] = False
    exact_or_tags = {k for k, v in _tag_ok.items() if v}
    _or_members: dict[str, list[str]] = {}

    for sf in spec.get("structure_filters", []) or []:
        if "op" in sf and "value" in sf:
            rc = _sf_to_count_filter(sf)
            if rc is not None:
                routed_counts.append(rc)
                notes.append("Auto-routed count condition from structure_filters to count_filters: "
                             f"{structure.count_label(rc)} {rc['op']} {rc['value']}.")
                continue
        _c = _compile_structure_filter(sf, exact_or_tags)
        if _c.get("exact_group"):
            _tag = sf.get("or_tag")
            if _tag:
                _or_members.setdefault(_tag, []).append(_c["exact_group"])
            elif _c["exact_group"] not in exact_groups:
                exact_groups.append(_c["exact_group"])
        if _c.get("elements_only"):
            only_elements = list(_c["elements_only"])
        _pure_smarts = (sf.get("present", True)
                        and _c.get("clause") == "m.mol @> %s::qmol"
                        and len(_c.get("params") or []) == 1)
        _tag_of = sf.get("or_tag")
        if _tag_of:
            or_all_smarts[_tag_of] = or_all_smarts.get(_tag_of, True) and bool(_pure_smarts)
            if _pure_smarts:
                or_smarts_members.setdefault(_tag_of, []).append(_c["params"][0])
        _droppable = (not _tag_of and _pure_smarts)
        if _droppable:
            droppable_structures.append(_c["params"][0])
        if _droppable and structure_in_python:
            python_structures.append(_c["params"][0])
            absorb(_c, add_clause=False)
        else:
            _route(sf, _c)
        _add_display(sf)

    for _tag in or_tag_order:
        if _or_members.get(_tag):
            exact_or_groups.append(_or_members[_tag])

    _has_index_cond = bool(where)
    for tag in or_tag_order:
        items = or_buckets[tag]
        _sm = or_smarts_members.get(tag) or []
        _pure = bool(or_all_smarts.get(tag)) and len(_sm) == len(items)
        if _pure:
            droppable_or_structures.extend(_sm)
        if _has_index_cond and _pure and structure_in_python:
            python_or_structures.append(_sm)
            notes.append(f"OR condition (at least one of {len(items)}, tag '{tag}') — the SMARTS bucket "
                         "was moved out of SQL and is judged in RDKit after the other conditions "
                         "narrow the candidates (avoids the BitmapOr plan collapse)")
            continue
        if _has_index_cond and len(_or_members.get(tag) or []) == len(items):
            notes.append(f"OR condition (at least one of {len(items)}, tag '{tag}') — evaluated after "
                         "the other conditions narrow the candidates")
            continue
        where.append("(" + " OR ".join(c for c, _ in items) + ")")
        for _, params in items:
            where_params.extend(params)
        notes.append(f"OR condition (at least one of {len(items)}, tag '{tag}')")

    formula_window = _formula_mass_window(
        list(spec.get("count_filters", []) or []) + routed_counts, only_elements)
    _skip_element_anchor = bool(formula_window and formula_anchor)

    count_filters: list[dict] = []
    for cf in (list(spec.get("count_filters", []) or []) + routed_counts):
        op = str(cf.get("op") or "").lower()
        if op not in _OPS and op != "between":
            warnings.append(f"[count condition] Unsupported operator: {cf.get('op')}")
            continue
        if cf.get("value") is None:
            warnings.append("[count condition] value is required.")
            continue
        if (not (cf.get("smarts") or cf.get("element") or cf.get("feature") or cf.get("group"))
                and isinstance(cf.get("isotope"), dict)):
            iso = cf["isotope"]
            if isinstance(iso, dict):
                r = structure.isotope_smarts(iso.get("element"), iso.get("mass"))
            else:
                r = {"status": "error", "reason": "isotope must be in {element, mass} form."}
            if r["status"] == "ok":
                cf = {**cf, "smarts": r["smarts"]}
            else:
                warnings.append(f"[count condition] invalid isotope: {r.get('reason')}")
                continue
        cf_anchor = None
        if not (cf.get("smarts") or cf.get("element") or cf.get("feature")) and cf.get("group"):
            rg = structure.resolve_group(cf["group"])
            if rg["status"] == "ok":
                cf = {**cf, "smarts": rg["smarts"], "group": rg["group"]}
                if rg.get("exact_judgement"):
                    cf_anchor = rg.get("anchor_smarts") or rg["smarts"]
            else:
                cands = rg.get("candidates") or []
                hint = f" Did you mean one of: {', '.join(cands)}?" if cands else " (specify smarts directly)"
                warnings.append(f"[count condition] unknown functional group: {cf.get('group')}.{hint}")
                continue
        if not (cf.get("smarts") or cf.get("element") or cf.get("feature")):
            warnings.append("[count condition] one of smarts/element/feature is required.")
            continue
        if cf.get("smarts"):
            vv = structure.validate_smarts(cf["smarts"])
            if not vv["valid"]:
                warnings.append(f"[count-condition SMARTS error] {cf['smarts']}: {vv.get('reason')}")
                continue
        if cf.get("element") and structure.allowed_atomic_nums([cf["element"]]) is None:
            warnings.append(
                f"[count condition] unknown element symbol: {cf['element']}. This count condition "
                f"was dropped. This key counts atoms of one ELEMENT, so it takes a symbol from the "
                f"periodic table. A total atom count is not one of them -- that is the formula term "
                f"'atoms' in a property filter's 'expr'.")
            continue
        if cf.get("feature") and not structure.known_feature(cf["feature"]):
            warnings.append(
                f"[count condition] unknown feature: {cf['feature']}. This count condition was "
                f"dropped. Countable features are: "
                + ", ".join(sorted(structure.FEATURE_SYNONYMS))
                + ". A total atom count is not one of them -- that is the formula term 'atoms' "
                  "in a property filter's 'expr'.")
            continue
        norm = {"op": op, "value": cf.get("value"), "value2": cf.get("value2")}
        for k in ("smarts", "element", "feature", "group"):
            if cf.get(k):
                norm[k] = cf[k]
        tag = cf.get("or_tag")
        if tag:
            norm["or_tag"] = str(tag)
        count_filters.append(norm)
        notes.append(f"Count condition (post-processing): {_describe_count(norm)} {op} {cf.get('value')}"
                     + (f" (OR group '{tag}')" if tag else ""))
        if not tag and cf.get("smarts"):
            min_req = None
            if op in _LOWER_OPS or op in ("eq", "=", "=="):
                min_req = cf.get("value")
            elif op == "between":
                try:
                    min_req = min(cf.get("value"), cf.get("value2"))
                except TypeError:
                    min_req = None
            if min_req is not None and min_req >= 1:
                where.append("m.mol @> %s::qmol")
                where_params.append(cf_anchor or cf["smarts"])
        elif not tag and cf.get("element") and str(cf["element"]).strip().upper() != "H":
            min_req = None
            if op in _LOWER_OPS or op in ("eq", "=", "=="):
                min_req = cf.get("value")
            elif op == "between":
                try:
                    min_req = min(cf.get("value"), cf.get("value2"))
                except TypeError:
                    min_req = None
            if min_req is not None and min_req >= 1 and not _skip_element_anchor:
                anchor_smarts = structure.element_smarts(cf["element"])
                if anchor_smarts:
                    where.append("m.mol @> %s::qmol")
                    where_params.append(anchor_smarts)

    path_filters: list[dict] = []
    for pf in spec.get("path_filters", []) or []:
        op = str(pf.get("op") or "").lower()
        if op not in _OPS and op != "between":
            warnings.append(f"[path condition] Unsupported operator: {pf.get('op')}")
            continue
        if pf.get("value") is None:
            warnings.append("[path condition] value (number of atoms between) is required.")
            continue
        sa, sb = pf.get("smarts_a"), pf.get("smarts_b")
        anchor_a = anchor_b = None
        la = pf.get("group_a") or sa
        lb = pf.get("group_b") or sb
        resolved_group_a = resolved_group_b = None
        if not sa and pf.get("group_a"):
            rg = structure.resolve_group(pf["group_a"])
            if rg["status"] != "ok":
                cands = rg.get("candidates") or []
                hint = f" Did you mean: {', '.join(cands)}?" if cands else " (specify smarts_a directly)"
                warnings.append(f"[path condition] unknown functional group: {pf.get('group_a')}.{hint}")
                continue
            sa = rg["smarts"]
            resolved_group_a = rg.get("group")
            if rg.get("exact_judgement"):
                anchor_a = rg.get("anchor_smarts") or sa
        if not sb and pf.get("group_b"):
            rg = structure.resolve_group(pf["group_b"])
            if rg["status"] != "ok":
                cands = rg.get("candidates") or []
                hint = f" Did you mean: {', '.join(cands)}?" if cands else " (specify smarts_b directly)"
                warnings.append(f"[path condition] unknown functional group: {pf.get('group_b')}.{hint}")
                continue
            sb = rg["smarts"]
            resolved_group_b = rg.get("group")
            if rg.get("exact_judgement"):
                anchor_b = rg.get("anchor_smarts") or sb
        if not sa or not sb:
            warnings.append("[path condition] both group_a/group_b (or smarts_a/smarts_b) are required.")
            continue
        if not structure.validate_smarts(sa)["valid"] or not structure.validate_smarts(sb)["valid"]:
            warnings.append(f"[path condition] SMARTS error: a={sa}, b={sb}")
            continue
        elements = pf.get("elements")
        if elements and structure.allowed_atomic_nums(elements) is None:
            warnings.append(f"[path condition] unknown element symbol present, element restriction ignored: {elements}")
            elements = None
        tag = pf.get("or_tag")
        entry = {"smarts_a": sa, "smarts_b": sb, "op": op,
                 "value": pf.get("value"), "value2": pf.get("value2"),
                 "elements": elements, "label": f"{la}-{lb}",
                 "group_a": resolved_group_a, "group_b": resolved_group_b}
        if tag:
            entry["or_tag"] = str(tag)
        path_filters.append(entry)
        if not tag:
            droppable_structures.extend([anchor_a or sa, anchor_b or sb])
            if structure_in_python:
                python_structures.extend([anchor_a or sa, anchor_b or sb])
            else:
                where.append("m.mol @> %s::qmol")
                where_params.append(anchor_a or sa)
                where.append("m.mol @> %s::qmol")
                where_params.append(anchor_b or sb)
        el_txt = f", elements {elements} only" if elements else ""
        tail = (f" (OR group '{tag}'; not index-anchored — combined with an OR sibling)" if tag
                else " (shortest-path basis; anchored on index by both functional groups present)")
        notes.append(f"Path condition (post-processing): atoms between {la}-{lb} {op} {pf.get('value')}"
                     f"{'~' + str(pf.get('value2')) if op == 'between' else ''}{el_txt}{tail}")

    sim = spec.get("similarity")
    sim_sort = False
    threshold = 0.5
    if sim:
        threshold_requested = float(sim.get("threshold", 0.5))
        threshold, _thr_clamped = _clamp_similarity_threshold(threshold_requested)
        sim_smiles = sim.get("smiles")
        if not sim_smiles and sim.get("name"):
            rn = naming.resolve_name(sim["name"])
            if rn["status"] == "ok":
                sim_smiles = rn["smiles"]
                notes.append(f"Name resolution: {sim['name']} -> {sim_smiles} ({rn['source']})")
            else:
                warnings.append(f"[similarity name] Name resolution failed: {sim['name']} ({rn.get('reason')})")
        if sim_smiles:
            select_extra.append("tanimoto_sml(m.mfp2, morganbv_fp(mol_from_smiles(%s))) AS similarity")
            select_params.append(sim_smiles)
            where.append("m.mfp2 %% morganbv_fp(mol_from_smiles(%s))")
            where_params.append(sim_smiles)
            if _thr_clamped:
                warnings.append(f"[similarity threshold floor] threshold {threshold_requested} was raised to "
                                f"{SIMILARITY_THRESHOLD_FLOOR} — a value that low stops the similarity index "
                                "from pruning meaningfully (see the similarity-underfilled guidance for a safer "
                                "way to get more results if this run underfills).")
            notes.append(f"Similarity (Tanimoto) threshold {threshold} or higher")
            if sim.get("sort"):
                sim_sort = True
                notes.append(f"Sorted by top similarity: approximate top-k among {CANDIDATE_POOL} candidates (not a global sort).")
            else:
                notes.append("Results are not sorted by similarity (for speed). To sort, set similarity.sort=true; "
                             "to get only closer candidates, raise the threshold.")

    order_by = None
    sort_code, sort_desc = None, False
    sort = spec.get("sort")
    if isinstance(sort, (list, tuple)):
        _rest = [x for x in list(sort)[1:] if isinstance(x, dict) and x.get("property")]
        sort = next((x for x in sort if isinstance(x, dict)), None)
        if _rest:
            warnings.append(
                "[multi-key sort] Only one sort key is supported, so the first was applied and "
                f"{', '.join(str(x.get('property')) for x in _rest)} was not. A sort does not "
                "filter anything — if those were meant as conditions ('low X', 'highly soluble'), "
                "express them as property_filters with a threshold instead, which is both a real "
                "condition and far more selective.")
    if sort is not None and not isinstance(sort, dict):
        warnings.append(f"[sort ignored] sort must be an object like "
                        f'{{"property": "mw", "direction": "asc"}} (got {type(sort).__name__}).')
        sort = None
    if sort:
        if sim_sort:
            warnings.append("Sort was specified for both similarity and property; similarity sort takes precedence.")
        else:
            rs = properties.resolve_property(sort.get("property"))
            if rs["status"] != "ok":
                warnings.append(f"[sort property ignored] {sort.get('property')} (cannot sort)")
            else:
                direction = "DESC" if str(sort.get("direction", "asc")).lower() in (
                    "desc", "descending", "내림차순") else "ASC"
                col = rs["column"]
                need_dense = True
                if rs["code"] not in prop_cols:
                    prop_cols.append(rs["code"])
                where.append(f"d.{col} IS NOT NULL")
                order_by = f"d.{col} {direction}"
                sort_code, sort_desc = rs["code"], (direction == "DESC")
                notes.append(f"Sort: {rs['code']} {direction} — ordered over everything the scan reached "
                             f"(on a small DB that is the full match set; on a large DB the scan can stop "
                             f"early, in which case it is the top-k of what was scanned).")
                _has_mw_bound = any(
                    isinstance(_p, dict)
                    and (properties.resolve_property(_p.get("property")) or {}).get("code") == "mw"
                    and str(_p.get("op") or "").strip().lower() in ("le", "lt", "between",
                                                                    "low", "very_low", "eq")
                    for _p in (spec.get("property_filters") or []))
                _bias = properties.size_bias_note(rs["code"], direction.lower(), context="sort")
                if _bias and not _has_mw_bound:
                    warnings.append(_bias)

    if formula_window and formula_anchor:
        _mwcol = properties.sql_column("mw")
        where.append(f"d.{_mwcol} BETWEEN %s AND %s")
        where_params.extend([formula_window[0], formula_window[1]])
        need_dense = True
        notes.append(
            f"Molecular-formula anchor: the formula fixes the monoisotopic mass, so the search is "
            f"narrowed by mw BETWEEN {formula_window[0]:.4f} AND {formula_window[1]:.4f} before the "
            f"exact per-element counts are verified. This is what makes a formula query tractable on "
            f"the full DB (element counts alone have no index anchor). Isotope-labelled entries "
            f"(~0.4% of the DB) fall outside this window and are not returned.")

    if derived_pending:
        return {"sql": None, "params": [], "notes": notes, "warnings": warnings,
                "prop_cols": prop_cols, "need_dense": need_dense, "similarity_threshold": None,
                "count_filters": count_filters, "path_filters": path_filters,
                "user_limit": spec.get("limit") or default_limit(), "display_units": display_units,
                "sql_limit": 0, "derived_pending": derived_pending}

    # count_filters/path_filters normally get an index anchor for free (the smarts/element
    # lower-bound existence checks above, or path_filters' own two-groups-present anchor), but some
    # conditions have none: a 'feature' condition such as chiral_centers has no SQL-pushable
    # equivalent in this cartridge, and an upper-bound-only or eq-0 count condition may have nothing
    # else to narrow on. Whenever count_filters or path_filters is non-empty but produced no anchor,
    # scan a bounded, deterministic candidate pool (ORDER BY m.id) instead of erroring, with a
    # caveat attached.
    _unanchored = bool(not where and (count_filters or path_filters))
    if _unanchored:
        where.append("TRUE")

    if not where:
        if any("[specific SMILES condition]" in w for w in warnings):
            raise SearchError("To check whether a specific SMILES is in the DB, use check_molecules_exist "
                              "(multiple) or lookup_molecule (single), not search_molecules.")
        raise _no_conditions_error(warnings,
                          "No search conditions. At least one of property/structure/similarity is required "
                          "(to prevent a full scan of 110M rows). You cannot search by count conditions alone, "
                          "so specify property/functional-group conditions together.")

    select_cols = ["m.id", "m.smiles"] + select_extra
    for code in prop_cols:
        c = properties.sql_column(code)
        select_cols.append(f"d.{c} AS {code}")
        if properties.has_std(code):
            select_cols.append(f'd."{code}_std" AS {code}_std')

    if need_dense:
        from_clause = ("FROM molecule_properties_dense d "
                       "JOIN molecules m ON m.id = d.molecule_id")
    else:
        from_clause = "FROM molecules m"

    req_cap = None
    if max_results is not None:
        try:
            req_cap = max(0, int(max_results))
        except (TypeError, ValueError):
            req_cap = None
    default_lim = default_limit() if req_cap is None else (req_cap or absolute_limit())
    hard_cap = max(absolute_limit(), req_cap or 0)
    user_specified = spec.get("limit") is not None
    user_limit = spec.get("limit", default_lim)
    try:
        user_limit = max(1, min(int(user_limit), hard_cap))
    except (TypeError, ValueError):
        user_limit = default_lim
    if req_cap:
        user_limit = min(user_limit, req_cap)
    if user_specified and user_limit > default_lim:
        warnings.append(f"[bulk query] The requested count ({user_limit}) is larger than the default "
                        f"limit ({default_lim}). Retrieval and post-processing may take longer.")
    sql_limit = max(user_limit, CANDIDATE_POOL) if (count_filters or path_filters) else user_limit
    if _unanchored:
        warnings.append(
            f"[unanchored count/path scan] No property/structure/similarity condition (or none that "
            f"could serve as an index anchor) was given, so there is no index to narrow on: rows are "
            f"read in id order, up to {sql_limit:,}, and filtered in Python/RDKit. Whether that reached "
            "the end of the matching set is reported as 'result_scope' - if it did not and recall "
            "matters, add another condition to narrow the search first.")

    core = (f"SELECT {', '.join(select_cols)}\n{from_clause}\n"
            f"WHERE {' AND '.join(where)}")

    fetch_limit = sql_limit if (count_filters or path_filters) else sql_limit + 1

    det = seed is not None
    stream_sql = None
    stream_order_det = None
    stream_order_sort = None
    sort_plan_risk = False
    sim_sort_tie = False
    if sim_sort:
        pool = max(fetch_limit, CANDIDATE_POOL)
        inner = f"{core}\nORDER BY m.id\nLIMIT {pool}" if det else f"{core}\nLIMIT {pool}"
        tie = ", id" if det else ""
        sql = (f"SELECT * FROM (\n{inner}\n) t "
               f"ORDER BY similarity DESC{tie} LIMIT {fetch_limit}")
        stream_sql = core
        stream_order_det = None
        sim_sort_tie = det
    elif order_by:
        tie = ", m.id" if det else ""
        sql = f"{core}\nORDER BY {order_by}{tie}\nLIMIT {fetch_limit}"
        stream_sql = core
        stream_order_sort = f"{order_by}{tie}"
        sort_plan_risk = ("m.mol" in core) or ("m.mfp2" in core)
        stream_order_det = None
    else:
        sql = (f"{core}\nORDER BY m.id\nLIMIT {fetch_limit}" if det
               else f"{core}\nLIMIT {fetch_limit}")
        stream_sql = core
        stream_order_det = "m.id" if det else None
    params = select_params + where_params

    _seen_keys = {_dc_key(cf) for cf in count_filters}
    _dedup_display: list[dict] = []
    for dc in display_counts:
        k = _dc_key(dc)
        if k in _seen_keys:
            continue
        _seen_keys.add(k)
        _dedup_display.append(dc)
    if _dedup_display:
        notes.append("The match count for the requested structure conditions (include/exclude/OR) is shown as a "
                     "'... count' column in each result. Exclude conditions should be 0 (filter verification), "
                     "and OR conditions show which side matched.")

    return {"sql": sql, "params": params, "stream_sql": stream_sql,
            "request_cap": req_cap,
            "stream_order_det": stream_order_det, "sim_sort_tie": sim_sort_tie,
            "stream_order_sort": stream_order_sort,
            "sort_code": sort_code, "sort_desc": sort_desc, "sort_tie": det,
            "sort_plan_risk": sort_plan_risk,
            "formula_window": formula_window,
            "droppable_structures": droppable_structures + droppable_or_structures,
            "python_structures": python_structures,
            "python_or_structures": python_or_structures,
            "from_clause": from_clause, "where_sql": " AND ".join(where),
            "notes": notes, "warnings": warnings,
            "prop_cols": prop_cols, "need_dense": need_dense, "sim_sort": sim_sort,
            "user_specified_limit": user_specified,
            "similarity_threshold": threshold if sim else None,
            "count_filters": count_filters, "path_filters": path_filters,
            "display_counts": _dedup_display,
            "user_limit": user_limit, "sql_limit": sql_limit,
            "display_units": display_units, "derived_pending": derived_pending,
            "exact_groups": exact_groups,
            "exact_or_groups": exact_or_groups}


_UNANCHORED_TAG = "[unanchored count/path scan]"


def _completeness(*, scanned: int, matched: int, stop_reason: str, scope: str,
                  profile_info: dict | None = None) -> dict[str, Any]:
    out = {
        "exhaustive": stop_reason == "exhausted",
        "stop_reason": stop_reason,
        "matched": matched,
        "scanned": scanned,
        "scope": scope,                 # full | candidate_pool | sample | streamed
    }
    if profile_info:
        out["profile"] = profile_info["profile"]
        if not profile_info.get("detected", True):
            out["profile_detected"] = False
    return out


def _search_completeness(compiled: dict, warnings: list, *, scanned: int, matched: int,
                         truncated: bool, profile_info: dict | None,
                         stream_stop: str | None = None) -> dict[str, Any]:
    post = bool(compiled.get("count_filters") or compiled.get("path_filters"))
    if any(_UNANCHORED_TAG in w for w in warnings):
        _saw_all = (stream_stop == "exhausted") if stream_stop is not None else (
            not truncated and scanned < int(compiled.get("sql_limit") or 0))
        return _completeness(scanned=scanned, matched=matched,
                             stop_reason="exhausted" if _saw_all else "unanchored_sample",
                             scope="candidate_pool" if _saw_all else "sample",
                             profile_info=profile_info)
    if stream_stop is not None:
        return _completeness(scanned=scanned, matched=matched, stop_reason=stream_stop,
                             scope="streamed", profile_info=profile_info)
    if compiled.get("sim_sort"):
        pool_full = scanned >= max(int(compiled.get("sql_limit") or 0), CANDIDATE_POOL)
        return _completeness(scanned=scanned, matched=matched,
                             stop_reason="scan_budget" if pool_full else "exhausted",
                             scope="candidate_pool", profile_info=profile_info)
    if post:
        pool_full = scanned >= int(compiled.get("sql_limit") or 0)
        if truncated:
            stop = "target_reached"
        elif pool_full:
            stop = "scan_budget"
        else:
            stop = "exhausted"
        return _completeness(scanned=scanned, matched=matched, stop_reason=stop,
                             scope="candidate_pool", profile_info=profile_info)
    return _completeness(scanned=scanned, matched=matched,
                         stop_reason="target_reached" if truncated else "exhausted",
                         scope="full", profile_info=profile_info)


@lru_cache(maxsize=512)
def _qmol(smarts: str):
    from rdkit import Chem
    try:
        return Chem.MolFromSmarts(smarts)
    except Exception:                       # noqa: BLE001
        return None


def _matches_any_smarts(smiles: str, smarts_list) -> bool:
    from rdkit import Chem
    mol = Chem.MolFromSmiles(smiles) if smiles else None
    if mol is None:
        return False
    for sm in smarts_list:
        q = _qmol(sm)
        if q is not None and mol.HasSubstructMatch(q):
            return True
    return False


def _matches_all_smarts(smiles: str, smarts_list) -> bool:
    from rdkit import Chem
    mol = Chem.MolFromSmiles(smiles) if smiles else None
    if mol is None:
        return False
    for sm in smarts_list:
        q = _qmol(sm)
        if q is None or not mol.HasSubstructMatch(q):
            return False
    return True


def _make_post_filter(count_filters: list, path_filters: list, display_counts: list,
                      exact_groups: list | None = None, exact_or_groups: list | None = None,
                      python_structures: list | None = None,
                      python_or_structures: list | None = None):
    exact_groups = exact_groups or []
    exact_or_groups = exact_or_groups or []
    python_structures = python_structures or []
    python_or_structures = python_or_structures or []
    if not (count_filters or path_filters or display_counts or exact_groups
            or exact_or_groups or python_structures or python_or_structures):
        return None, []

    used: set[str] = {"id", "smiles", "similarity"}

    def _uniq(name: str) -> str:
        k, i = name, 2
        while k in used:
            k, i = f"{name} ({i})", i + 1
        used.add(k)
        return k

    for cf in count_filters:
        cf["_col"] = _uniq(f"{structure.count_label(cf)} count")
    for pf in path_filters:
        pf["_col"] = _uniq(f"atoms between {pf.get('label') or 'path'}")
    for dc in display_counts:
        dc["_col"] = _uniq(f"{structure.count_label(dc)} count")
    extra_cols = ([cf["_col"] for cf in count_filters]
                  + [pf["_col"] for pf in path_filters]
                  + [dc["_col"] for dc in display_counts])

    bundle = (count_filters, path_filters, display_counts, exact_groups, exact_or_groups,
              python_structures, python_or_structures)

    def keep(rows: list) -> list:
        return _keep_rows_parallel(rows, bundle)

    return keep, extra_cols


def _keep_rows(rows: list, bundle: tuple) -> list:
    (count_filters, path_filters, display_counts, exact_groups, exact_or_groups,
     python_structures, python_or_structures) = bundle
    passed = []
    for r in rows:
        smi = r[1]
        if python_structures and not _matches_all_smarts(smi, python_structures):
            continue
        if python_or_structures and not all(_matches_any_smarts(smi, bucket)
                                            for bucket in python_or_structures):
            continue
        if exact_groups and not all(structure.resolved_group_matches(smi, g)
                                    for g in exact_groups):
            continue
        if exact_or_groups and not all(any(structure.resolved_group_matches(smi, g)
                                           for g in bucket)
                                       for bucket in exact_or_groups):
            continue
        ok_c, cvals = _eval_counts(smi, count_filters)
        if not ok_c:
            continue
        ok_p, pvals = _eval_paths(smi, path_filters)
        if not ok_p:
            continue
        dvals = _eval_display(smi, display_counts)
        passed.append(list(r) + [cvals.get(cf["_col"]) for cf in count_filters]
                      + [pvals.get(pf["_col"]) for pf in path_filters]
                      + [dvals.get(dc["_col"]) for dc in display_counts])
    return passed


_POOL = None
_POOL_N = 0


def _pool(n: int):
    global _POOL, _POOL_N
    if _POOL is not None and _POOL_N == n:
        return _POOL
    import concurrent.futures as _cf
    import multiprocessing as _mp
    import os as _os
    import sys as _sys
    import threading as _threading
    if _POOL is not None:
        _POOL.shutdown(wait=False, cancel_futures=True)
        _POOL = None
    main = _sys.modules.get("__main__")
    main_file = getattr(main, "__file__", None)
    importable = bool(main_file) and _os.path.isfile(main_file)
    if importable:
        method = "forkserver"
    elif _threading.active_count() <= 1:
        method = "fork"
    else:
        raise RuntimeError("no safe start method (threaded process without an importable __main__)")
    ctx = _mp.get_context(method)
    _POOL = _cf.ProcessPoolExecutor(max_workers=n, mp_context=ctx)
    _POOL_N = n
    return _POOL


def shutdown_pool(wait: bool = False) -> None:
    """Shut the worker pool down. This must be called before the process exits.

Without it the forkserver tree survives as orphaned processes and accumulates across
restarts. The pool cleans itself up only when the interpreter exits normally, so a
long-lived process that is terminated by a signal has to call this from its signal handler.
    """
    global _POOL, _POOL_N
    if _POOL is not None:
        try:
            _POOL.shutdown(wait=wait, cancel_futures=True)
        except Exception:
            pass
        _POOL, _POOL_N = None, 0


_atexit.register(shutdown_pool)


def _keep_rows_parallel(rows: list, bundle: tuple) -> list:
    n = post_filter_workers()
    min_rows = post_filter_min_rows()
    if n <= 1 or len(rows) < min_rows:
        return _keep_rows(rows, bundle)
    try:
        chunks = max(1, min(n, len(rows) // max(1, min_rows // 4)))
        size = (len(rows) + chunks - 1) // chunks
        parts = [rows[i:i + size] for i in range(0, len(rows), size)]
        ex = _pool(n)
        out: list = []
        for got in ex.map(_keep_rows, parts, [bundle] * len(parts)):
            out.extend(got)
        return out
    except Exception:
        return _keep_rows(rows, bundle)


def _uses_harness_sort(compiled: dict, profile_info: dict | None) -> bool:
    return bool(compiled.get("stream_order_sort")
                and compiled.get("sort_plan_risk")
                and (profile_info or {}).get("profile") == scale.BOUNDED)


def _never_unbounded(target, scan_rows, time_ms, b: dict) -> int | None:
    if target is not None or scan_rows or time_ms:
        return scan_rows
    return int(b.get("max_scan_budget_rows") or 40_000_000)


def _budget_for(compiled: dict, profile_info: dict | None,
                timeout_ms: int = db.DEFAULT_TIMEOUT_MS) -> "streaming.Budget":
    post = bool(compiled.get("count_filters") or compiled.get("path_filters"))
    user_limit = int(compiled["user_limit"])
    prof = (profile_info or {}).get("profile", scale.EXHAUSTIVE)
    b = (profile_info or {}).get("budget") or {}
    if compiled.get("sim_sort") or _uses_harness_sort(compiled, profile_info):
        _scan = b.get("scan_budget_rows") if prof == scale.BOUNDED else max(user_limit, CANDIDATE_POOL)
        _time = int(b.get("time_budget_ms")) if prof == scale.BOUNDED and b.get("time_budget_ms") else None
        _scan = int(_scan) if _scan else None
        _scan = _never_unbounded(None, _scan, _time, b)
        return streaming.Budget(
            target=None,
            scan_rows=_scan,
            time_ms=_time,
            page_size=int(b.get("page_size") or 2000),
            first_page_size=int(b.get("first_page_size") or 200),
            stmt_timeout_ms=int(b.get("fetch_timeout_ms") or timeout_ms))
    if prof == scale.BOUNDED:
        req_cap = compiled.get("request_cap")
        if req_cap == 0:
            default_target = None
        elif req_cap:
            default_target = int(req_cap)
        else:
            default_target = int(b.get("target_matches") or user_limit)
        if not compiled.get("user_specified_limit") and default_target is None:
            _scan0 = _never_unbounded(None, b.get("scan_budget_rows"), b.get("time_budget_ms"), b)
            return streaming.Budget(target=None,
                                    scan_rows=_scan0,
                                    time_ms=b.get("time_budget_ms"),
                                    page_size=int(b.get("page_size") or 2000),
                                    first_page_size=int(b.get("first_page_size") or 200),
                                    stmt_timeout_ms=timeout_ms)
        target = user_limit if compiled.get("user_specified_limit") else default_target
        scan_rows = b.get("scan_budget_rows")
        time_ms = b.get("time_budget_ms")
        base_target = int(b.get("target_matches") or 0)
        want = target if target else req_cap
        if want and base_target > 0 and want > base_target:
            k = want / base_target
            if time_ms:
                time_ms = min(int(time_ms * k), int(b.get("max_time_budget_ms") or 1_800_000))
            if scan_rows:
                scan_rows = min(int(scan_rows * k), int(b.get("max_scan_budget_rows") or 40_000_000))
        return streaming.Budget(target=min(target, user_limit) if compiled.get(
                                    "user_specified_limit") else target,
                                scan_rows=scan_rows,
                                time_ms=time_ms,
                                page_size=int(b.get("page_size") or 2000),
                                first_page_size=int(b.get("first_page_size") or 200),
                                stmt_timeout_ms=int(b.get("fetch_timeout_ms") or timeout_ms))
    return streaming.Budget(target=user_limit,
                            scan_rows=int(compiled["sql_limit"]) if post else None,
                            time_ms=None,
                            page_size=int(b.get("max_rows") or 100_000))


def search_molecules(spec: dict, config_path=None,
                     timeout_ms: int = db.DEFAULT_TIMEOUT_MS,
                     seed: int | None = None, on_page=None,
                     max_results: int | None = None) -> dict[str, Any]:
    """Compile and run a spec, returning the matching rows. Read-only, with LIMIT and timeout
enforced.

on_page is an optional callback invoked once per batch that passes the filters, receiving
the columns, the rows, and the running matched and scanned counts. It exists so a long
search can emit results as they are found instead of holding everything back until the end;
it is harness-only and never reaches the model. Omitting it changes nothing else.
    """
    spec_raw = spec
    _reject_qualitative_expr(spec)
    _quals = [pf for pf in (spec.get("property_filters") or [])
              if isinstance(pf, dict) and properties.qualitative_level(pf.get("op"))
              and pf.get("value") is None]
    if _quals:
        return _qualitative_pending(spec, _quals, config_path=config_path, timeout_ms=timeout_ms)
    _reject_qualitative_expr(spec)
    spec, qual_notes, qual_warnings = resolve_qualitative_filters(spec, config_path=config_path)
    sane = sanity.check_spec(spec)
    soft = list(sane.get("warnings") or []) + qual_warnings
    if sane.get("status") == "impossible":
        return {"status": "impossible", "columns": [], "rows": [], "rowcount": 0,
                "truncated": False, "reasons": sane["reasons"], "notes": [],
                "warnings": soft, "caveat": PREDICTED_CAVEAT, "sql": None, "params": []}

    compiled = compile_search(spec, seed=seed, max_results=max_results)

    if compiled.get("derived_pending"):
        dp = compiled["derived_pending"]
        return {"status": "derived_pending", "columns": [], "rows": [], "rowcount": 0,
                "truncated": False, "derived": dp,
                "reasons": [f"{d['property']} = {d['formula']} (base: {', '.join(d['base'])})" for d in dp],
                "notes": qual_notes + compiled["notes"], "warnings": list(compiled["warnings"]) + soft,
                "caveat": PREDICTED_CAVEAT, "sql": None, "params": []}

    count_filters = compiled["count_filters"]
    path_filters = compiled.get("path_filters") or []
    display_counts = compiled.get("display_counts") or []
    executed_sql = None
    base = {"sql": compiled["sql"], "params": compiled["params"],
            "notes": qual_notes + compiled["notes"], "warnings": list(compiled["warnings"]) + soft,
            "display_units": compiled.get("display_units", {}), "caveat": PREDICTED_CAVEAT}

    conn = None
    profile_info = None
    try:
        conn = db.get_connection(config_path=config_path, timeout_ms=timeout_ms)
        profile_info = scale.resolve(config_path=config_path, conn=conn)
        if (compiled.get("formula_window")
                and (profile_info or {}).get("profile") == scale.BOUNDED):
            compiled = compile_search(spec, seed=seed, max_results=max_results,
                                      formula_anchor=True)
            count_filters = compiled["count_filters"]
            path_filters = compiled.get("path_filters") or []
            display_counts = compiled.get("display_counts") or []
            base = {**base, "sql": compiled["sql"], "params": compiled["params"],
                    "notes": qual_notes + compiled["notes"],
                    "warnings": list(compiled["warnings"]) + soft}
        py_structures: list = []
        py_or_structures: list = []
        if (compiled.get("droppable_structures")
                and (profile_info or {}).get("profile") == scale.BOUNDED
                and any(c.startswith("d.") for c in (compiled.get("where_sql") or "").split(" AND "))):
            if not any(_structure_is_good_anchor(conn, sm)
                       for sm in compiled["droppable_structures"]):
                _alt = compile_search(spec, seed=seed, max_results=max_results,
                                      formula_anchor=bool(compiled.get("formula_window")),
                                      structure_in_python=True)
                compiled = _alt
                py_structures = list(_alt.get("python_structures") or [])
                py_or_structures = list(_alt.get("python_or_structures") or [])
                count_filters = compiled["count_filters"]
                path_filters = compiled.get("path_filters") or []
                display_counts = compiled.get("display_counts") or []
                base = {**base, "sql": compiled["sql"], "params": compiled["params"],
                        "notes": qual_notes + compiled["notes"] + [
                            "The structure condition(s) are common in this database, so they were "
                            "moved out of SQL and are judged in RDKit instead; the property "
                            "conditions drive the scan. This avoids the plan collapse where a "
                            "substructure index co-exists with property filters and no batch "
                            "completes. Results are identical either way."],
                        "warnings": list(compiled["warnings"]) + soft}
        if compiled["similarity_threshold"] is not None:
            thr = float(compiled["similarity_threshold"])
            with conn.cursor() as cur:
                cur.execute(f"SET rdkit.tanimoto_threshold = {thr};")
        exact_groups = compiled.get("exact_groups") or []
        exact_or_groups = compiled.get("exact_or_groups") or []
        post_filter, extra_cols = _make_post_filter(count_filters, path_filters, display_counts,
                                                    exact_groups, exact_or_groups,
                                                    python_structures=py_structures,
                                                    python_or_structures=py_or_structures)
        budget = _budget_for(compiled, profile_info, timeout_ms)
        if not compiled.get("stream_sql"):
            raw = db.run_select(compiled["sql"], params=compiled["params"], conn=conn,
                                timeout_ms=timeout_ms, max_rows=compiled["sql_limit"])
            columns, cand = raw["columns"], raw["rows"]
            scanned = len(cand)
            passed = cand if post_filter is None else post_filter(cand)
            stream_stop = None
            truncated = raw["truncated"]
            if len(passed) > compiled["user_limit"]:
                passed = passed[:compiled["user_limit"]]
                truncated = True
            out = {"columns": columns, "rows": passed, "scanned": scanned,
                   "stop_reason": None, "has_more": truncated}
        else:
            drops = bool(count_filters or path_filters or exact_groups or exact_or_groups
                         or py_structures or py_or_structures)
            cap = budget.scan_rows
            if cap is None and budget.target is not None and not drops:
                cap = budget.target + 1
            stream_sql = compiled["stream_sql"]
            if (compiled.get("stream_order_det")
                    and (profile_info or {}).get("profile") != scale.BOUNDED):
                stream_sql = f"{stream_sql}\nORDER BY {compiled['stream_order_det']}"
            harness_sort = _uses_harness_sort(compiled, profile_info)
            if compiled.get("stream_order_sort") and not harness_sort:
                stream_sql = f"{stream_sql}\nORDER BY {compiled['stream_order_sort']}"
            if cap:
                stream_sql = f"{stream_sql}\nLIMIT {int(cap)}"
            executed_sql = stream_sql
            _cb = None
            if on_page is not None:
                def _cb(cols, kept, matched, scanned):
                    on_page({"columns": cols, "rows": kept, "matched": matched, "scanned": scanned})
            out = streaming.run(conn, stream_sql, compiled["params"], budget,
                                keep=post_filter,
                                drops=drops, on_batch=_cb)
            stream_stop = out["stop_reason"]
            truncated = out["has_more"]
            if harness_sort and out["rows"]:
                _sc = compiled.get("sort_code")
                _si = out["columns"].index(_sc) if _sc in (out["columns"] or []) else None
                if _si is not None:
                    _desc = bool(compiled.get("sort_desc"))
                    out["rows"].sort(key=lambda r: (
                        -(r[_si] if r[_si] is not None else float("-inf")) if _desc
                        else (r[_si] if r[_si] is not None else float("inf")),
                        r[0] if compiled.get("sort_tie") else 0))
                    if len(out["rows"]) > compiled["user_limit"]:
                        out["rows"] = out["rows"][:compiled["user_limit"]]
                        truncated = True
                    base = {**base, "warnings": base["warnings"] + [
                        f"Sorted by {_sc} over the candidates examined within the budget, not over the whole DB "
                        f"— this is an approximate top-k. Say so when presenting the ranking, and add more "
                        f"selective conditions if an exact ranking is needed."]}
            if compiled.get("sim_sort") and out["rows"]:
                si = out["columns"].index("similarity") if "similarity" in out["columns"] else None
                if si is not None:
                    out["rows"].sort(key=lambda r: (-(r[si] if r[si] is not None else -1),
                                                    r[0] if compiled.get("sim_sort_tie") else 0))
                    if len(out["rows"]) > compiled["user_limit"]:
                        out["rows"] = out["rows"][:compiled["user_limit"]]
                        truncated = True
    except psycopg.errors.QueryCanceled:
        return {**base, "status": "timeout", "columns": [], "rows": [], "rowcount": 0,
                "truncated": False,
                "completeness": _completeness(scanned=0, matched=0, stop_reason="time_budget",
                                              scope="full", profile_info=profile_info),
                "warnings": base["warnings"] + [
                    f"The query did not finish within {timeout_ms/1000:.0f}s. The conditions may be too broad or a "
                    f"combination that cannot be narrowed by an index (e.g. many negative substructures). "
                    f"Narrow the conditions."]}
    except psycopg.Error as e:
        return {**base, "status": "db_error", "columns": [], "rows": [], "rowcount": 0,
                "truncated": False,
                "warnings": base["warnings"] + [f"DB error: {type(e).__name__}: {e}"]}
    finally:
        if conn is not None:
            conn.close()

    if executed_sql:
        base = {**base, "sql": executed_sql}

    columns, rows = out["columns"], out["rows"]
    scanned = out["scanned"]
    if columns and extra_cols:
        columns = columns + extra_cols
    warnings = list(base["warnings"])

    if count_filters or path_filters:
        user_limit = compiled["user_limit"]
        if stream_stop in ("scan_budget", "time_budget") and len(rows) < user_limit:
            warnings.append(f"{len(rows)} passed the conditions (within the candidate pool of "
                            f"{compiled['sql_limit']}). There may be more, so narrow with other conditions or adjust the limit.")

    sim_threshold = compiled.get("similarity_threshold")
    user_limit = compiled.get("user_limit")
    if sim_threshold is not None and user_limit and 0 < len(rows) < user_limit:
        warnings.append(f"[similarity underfilled] Only {len(rows)} molecule(s) matched at similarity "
                        f">= {sim_threshold} (requested up to {user_limit}). There may be no closer molecules, "
                        f"or a lower similarity.threshold may surface more.")


    return {**base, "warnings": warnings, "status": "ok", "columns": columns,
            "rows": rows, "rowcount": len(rows), "truncated": truncated,
            "completeness": _search_completeness(compiled, warnings, scanned=scanned,
                                                 matched=len(rows), truncated=truncated,
                                                 profile_info=profile_info,
                                                 stream_stop=stream_stop)}


_AGG_UNSUPPORTED_KEYS = ("count_filters", "path_filters", "sort", "limit")

_ALL_STATS = ("mean", "min", "max", "median", "std")
_STAT_SQL = {
    "mean": "AVG({e})",
    "min": "MIN({e})",
    "max": "MAX({e})",
    "median": "PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY {e})",
    "std": "STDDEV_SAMP({e})",
}


def compile_aggregate(spec: dict, allow_anchor: bool = False) -> dict[str, Any]:
    """Compile a spec into an aggregate query rather than a row listing.

The conditions are compiled by the same helpers compile_search uses, so a condition means
exactly the same thing in both. Only the SELECT differs: one row of count, average, minimum,
maximum, standard deviation or percentile.

Omitting the property selects count-only mode, which computes nothing but COUNT(*).
    """
    where: list[str] = []
    where_params: list = []
    notes: list[str] = []
    warnings: list[str] = []
    need_mol = False
    need_dense = False

    for key in _AGG_UNSUPPORTED_KEYS:
        if spec.get(key):
            warnings.append(
                f"[not supported in aggregate] '{key}' relies on row-level post-processing over a bounded "
                "candidate pool (approximate), which cannot be combined with an exact aggregate over the full "
                f"matching population, so it was ignored. Use search_molecules to inspect matches for '{key}'.")

    def absorb(c: dict, add_clause: bool = True) -> None:
        nonlocal need_mol, need_dense
        notes.extend(c["notes"])
        warnings.extend(c["warnings"])
        need_dense = need_dense or c.get("need_dense", False)
        need_mol = need_mol or bool(c.get("need_mol"))
        if add_clause and c["clause"]:
            where.append(c["clause"])
            where_params.extend(c["params"])
            if c["clause"].startswith("m.") or "(m." in c["clause"]:
                need_mol = True

    or_buckets: dict[str, list[tuple[str, list]]] = {}
    or_tag_order: list[str] = []

    def _route(cond: dict, c: dict) -> None:
        nonlocal need_mol
        tag = cond.get("or_tag")
        if tag:
            tag = str(tag)
            if c["clause"]:
                if tag not in or_buckets:
                    or_buckets[tag] = []
                    or_tag_order.append(tag)
                or_buckets[tag].append((c["clause"], c["params"]))
                if c["clause"].startswith("m.") or "(m." in c["clause"]:
                    need_mol = True
            absorb(c, add_clause=False)
        else:
            absorb(c)

    t_ref = spec.get("temperature")
    for pf in spec.get("property_filters", []) or []:
        _route(pf, _compile_property_filter(pf, t_ref=t_ref))

    approx_groups: list[str] = []
    for sf in spec.get("structure_filters", []) or []:
        if "op" in sf and "value" in sf:
            warnings.append(
                "[not supported in aggregate] a 'count' condition (op/value) in structure_filters requires "
                "count_filters-style RDKit post-processing, which aggregate_molecules does not support; use "
                "search_molecules instead.")
            continue
        _c = _compile_structure_filter(sf, allow_anchor=allow_anchor)
        if _c.get("approx_group") and _c["approx_group"] not in approx_groups:
            approx_groups.append(_c["approx_group"])
        _route(sf, _c)

    for tag in or_tag_order:
        items = or_buckets[tag]
        where.append("(" + " OR ".join(c for c, _ in items) + ")")
        for _, params in items:
            where_params.extend(params)
        notes.append(f"OR condition (at least one of {len(items)}, tag '{tag}')")

    threshold = None
    sim = spec.get("similarity")
    if sim:
        threshold_requested = float(sim.get("threshold", 0.5))
        threshold, _thr_clamped = _clamp_similarity_threshold(threshold_requested)
        sim_smiles = sim.get("smiles")
        if not sim_smiles and sim.get("name"):
            rn = naming.resolve_name(sim["name"])
            if rn["status"] == "ok":
                sim_smiles = rn["smiles"]
                notes.append(f"Name resolution: {sim['name']} -> {sim_smiles} ({rn['source']})")
            else:
                warnings.append(f"[similarity name] Name resolution failed: {sim['name']} ({rn.get('reason')})")
        if sim_smiles:
            where.append("m.mfp2 %% morganbv_fp(mol_from_smiles(%s))")
            where_params.append(sim_smiles)
            need_mol = True
            if _thr_clamped:
                warnings.append(f"[similarity threshold floor] threshold {threshold_requested} was raised to "
                                f"{SIMILARITY_THRESHOLD_FLOOR} — a value that low stops the similarity index "
                                "from pruning meaningfully and would aggregate over an arbitrary, non-similarity "
                                "sample instead of the actually-similar population.")
            notes.append(f"Similarity (Tanimoto) threshold {threshold} or higher")
        else:
            threshold = None

    if not spec.get("property"):
        if not where:
            raise _no_conditions_error(warnings,
                              "No search conditions. At least one of property_filters/structure_filters/"
                              "similarity is required (to prevent an aggregate over all 110M rows).")
        from_clause = ("FROM molecule_properties_dense d JOIN molecules m ON m.id = d.molecule_id" if (need_dense and need_mol)
                       else "FROM molecule_properties_dense d" if need_dense
                       else "FROM molecules m")
        sql = f"SELECT COUNT(*) AS matched\n{from_clause}\nWHERE {' AND '.join(where)}"
        return {"sql": sql, "params": where_params, "notes": notes, "warnings": warnings, "status": "ok",
                "count_only": True, "similarity_threshold": threshold,
                "from_clause": from_clause, "where_sql": " AND ".join(where),
                "approx_groups": approx_groups}

    target = properties.resolve_property(spec.get("property"))
    if target["status"] == "unsupported":
        return {"sql": None, "params": [], "notes": notes, "status": "unsupported",
                "hint": target.get("hint"), "reason": target.get("reason"),
                "warnings": warnings + [f"[unsupported property] {spec.get('property')}: {target.get('reason')}"]}
    if target["status"] == "derived":
        expr = properties.derived_sql_expr(target["derived"], t_ref=t_ref)
        if not expr:
            return {"sql": None, "params": [], "notes": notes, "warnings": warnings,
                    "status": "derived_pending",
                    "derived": {"property": spec.get("property"), "name": target["name"],
                               "unit": target["unit"], "formula": target["formula"], "base": target["base"]}}
        target_code = target["derived"]
        target_expr = f"({expr})"
        target_unit = target["unit"]
        display_unit = None
        notes.append(f"Derived property calculation: {target_code} = {target['formula']} [{target_unit}]")
        if properties.DERIVED.get(target_code, {}).get("temp_dependent"):
            resolved_t = t_ref if t_ref is not None else properties.DERIVED[target_code].get("default_temp", 25.0)
            notes.append(f"{target_code}: phase resolved per molecule (its own mp/bp) at a {resolved_t}°C "
                        "reference temperature -- pass a top-level 'temperature' to use a different one.")
        if spec.get("unit") and str(spec["unit"]).strip().lower() not in ("", str(target_unit).lower()):
            warnings.append(f"{target_code} is not subject to unit conversion -> unit '{spec['unit']}' ignored")
    elif target["status"] == "ok":
        target_code = target["code"]
        target_expr = f"d.{target['column']}"
        target_unit = target["db_unit"]
        display_unit = None
        req_unit = spec.get("unit")
        if req_unit:
            if target.get("quantity"):
                un = units.normalize_unit(req_unit)
                try:
                    units.convert(1.0, target_unit, un)
                    display_unit = un
                except units.UnitError as e:
                    warnings.append(f"[unit conversion] {target_code} unit conversion failed ({req_unit}): {e}")
            else:
                notes.append(f"{target_code} is not subject to unit conversion -> unit '{req_unit}' ignored")
    else:
        _rp = properties.resolve_property(spec.get("property"))
        return {"sql": None, "params": [], "notes": notes, "warnings":
                warnings + [f"[unknown property] {spec.get('property')} (check with get_property_info)"],
                "status": "unsupported",
                "hint": _rp.get("hint"),
                "reason": _rp.get("reason")
                          or f"{spec.get('property')} is not a property stored in this DB."}

    if not where:
        raise _no_conditions_error(warnings,
                          "No search conditions. At least one of property_filters/structure_filters/"
                          "similarity is required (to prevent an aggregate over all 110M rows). "
                          "For the unconditional distribution of a property across the whole DB, use "
                          "get_property_info instead.")

    requested_stats = spec.get("stats")
    if requested_stats:
        stat_list = [s for s in requested_stats if s in _ALL_STATS]
        unknown = [s for s in requested_stats if s not in _ALL_STATS]
        if unknown:
            warnings.append(f"[ignored] unknown stats {unknown} in 'stats' (supported: {list(_ALL_STATS)}).")
        if not stat_list:
            stat_list = list(_ALL_STATS)
    else:
        stat_list = list(_ALL_STATS)
    stat_cols = ", ".join(f"{_STAT_SQL[s].format(e=target_expr)} AS {s}" for s in stat_list)
    select_cols = f"COUNT(*) AS matched, COUNT({target_expr}) AS value_count, {stat_cols}"
    from_clause = ("FROM molecule_properties_dense d JOIN molecules m ON m.id = d.molecule_id" if need_mol
                   else "FROM molecule_properties_dense d")
    sql = f"SELECT {select_cols}\n{from_clause}\nWHERE {' AND '.join(where)}"

    return {"sql": sql, "params": where_params, "notes": notes, "warnings": warnings, "status": "ok",
            "count_only": False, "target_code": target_code, "target_unit": target_unit,
            "display_unit": display_unit, "similarity_threshold": threshold, "stat_list": stat_list,
            "from_clause": from_clause, "where_sql": " AND ".join(where),
            "target_expr": target_expr, "need_mol": need_mol, "approx_groups": approx_groups,
            "requested_stats": stat_list if requested_stats else None}



def _agg_cfg(key: str, default):
    node = appconfig.get("scale", "aggregate", None)
    if isinstance(node, dict) and node.get(key) is not None:
        try:
            return int(node[key])
        except (TypeError, ValueError):
            return default
    return default


_STRUCT_ANCHOR: dict[str, bool] = {}


def _structure_is_good_anchor(conn, smarts: str, probe_rows: int = 2000,
                              timeout_ms: int = 3000) -> bool:
    if smarts in _STRUCT_ANCHOR:
        return _STRUCT_ANCHOR[smarts]
    good = False
    try:
        with conn.cursor() as cur:
            cur.execute(f"SET statement_timeout = {int(timeout_ms)};")
            n = 0
            for _ in cur.stream("SELECT 1 FROM molecules WHERE mol @> %s::qmol LIMIT %s",
                                (smarts, int(probe_rows))):
                n += 1
        good = n < probe_rows
    except Exception:
        good = False
        try:
            conn.rollback()
        except Exception:                 # noqa: BLE001
            pass
    _STRUCT_ANCHOR[smarts] = good
    return good


def _estimate_matched(conn, compiled: dict, timeout_ms: int) -> int | None:
    if not compiled.get("from_clause") or not compiled.get("where_sql"):
        return None
    sql = f"SELECT 1\n{compiled['from_clause']}\nWHERE {compiled['where_sql']}"
    try:
        with conn.cursor() as cur:
            cur.execute(f"SET statement_timeout = {int(timeout_ms)};")
            cur.execute("EXPLAIN (FORMAT JSON) " + sql, compiled["params"] or None)
            plan = cur.fetchone()[0]
        node = plan[0]["Plan"] if isinstance(plan, list) else plan["Plan"]
        return int(node.get("Plan Rows") or 0)
    except Exception:
        return None


def _sample_percent(estimated: int, target_matches: int) -> float:
    if estimated <= 0:
        return 100.0
    pct = target_matches / estimated * 100.0
    return max(0.001, min(100.0, pct))


def _aggregate_streamed_exact(conn, spec: dict, compiled: dict, base: dict,
                              profile_info: dict | None, timeout_ms: int) -> dict[str, Any] | None:
    anchored = compile_aggregate(spec, allow_anchor=True)
    if anchored.get("status") != "ok" or not anchored.get("where_sql"):
        return None
    cand_max = _agg_cfg("streamed_exact_max_candidates", 5000)
    cand = _estimate_matched(conn, anchored, timeout_ms=5_000)
    if cand is not None and cand > cand_max:
        return None
    target_expr = anchored.get("target_expr")
    exact_groups = anchored.get("approx_groups") or compiled.get("approx_groups") or []
    from_clause = anchored["from_clause"]
    if "JOIN molecules m" not in from_clause and "FROM molecules m" not in from_clause:
        return None
    cols = "m.smiles" + (f", {target_expr} AS v" if target_expr else "")
    sql = f"SELECT {cols}\n{from_clause}\nWHERE {anchored['where_sql']}"

    b = (profile_info or {}).get("budget") or {}
    bounded = (profile_info or {}).get("profile") == scale.BOUNDED
    budget = streaming.Budget(
        target=None,
        scan_rows=int(b.get("scan_budget_rows")) if bounded and b.get("scan_budget_rows") else None,
        time_ms=int(b.get("time_budget_ms")) if bounded and b.get("time_budget_ms") else timeout_ms,
        page_size=int(b.get("page_size") or 2000),
        first_page_size=int(b.get("first_page_size") or 200),
stmt_timeout_ms=timeout_ms)

    def keep(rows):
        return [r for r in rows
                if all(structure.resolved_group_matches(r[0], g) for g in exact_groups)]

    try:
        out = streaming.run(conn, sql, anchored["params"], budget, keep=keep)
    except psycopg.Error:
        return None
    if out["stop_reason"] != "exhausted":
        return None
    rows = out["rows"]
    matched = len(rows)
    if not matched:
        return {**base, "status": "no_matches", "exact": True,
                "method": "streamed_exact", "matched": 0, "warnings": base["warnings"]}
    if compiled.get("count_only"):
        return {**base, "status": "ok", "exact": True, "method": "streamed_exact",
                "matched": matched, "scanned": out["scanned"], "warnings": base["warnings"]}

    vals = sorted(v for _, v in rows if isinstance(v, (int, float)))
    if not vals:
        return None
    n = len(vals)
    mean = sum(vals) / n
    var = sum((x - mean) ** 2 for x in vals) / (n - 1) if n > 1 else 0.0
    mid = n // 2
    median = vals[mid] if n % 2 else (vals[mid - 1] + vals[mid]) / 2
    full = {"mean": mean, "min": vals[0], "max": vals[-1], "median": median, "std": var ** 0.5}
    raw = {k: round(full[k], 6) for k in compiled["stat_list"] if k in full}
    if "std" in raw:
        raw["stddev"] = raw.pop("std")
    return {**base, "status": "ok", "exact": True, "method": "streamed_exact",
            "property": compiled["target_code"],
            "unit": properties.display_unit(compiled["target_unit"]) or compiled["target_unit"],
            "matched": matched, "value_count": n, "scanned": out["scanned"],
            "requested_stats": compiled.get("requested_stats"), **raw,
            "warnings": base["warnings"]}


def _aggregate_estimated(conn, compiled: dict, base: dict, estimated: int,
                         timeout_ms: int) -> dict[str, Any] | None:
    note_common = (f"about {estimated:,} molecules match — too many to aggregate exactly within the time "
                   "limit, so this answer is not an exact figure. State that it is approximate.")
    if compiled.get("approx_groups"):
        note_common += (" The functional-group condition is also approximated by its SMARTS pattern here "
                        "(the exact per-molecule check is only affordable on the smaller, exact path).")
    if compiled.get("count_only"):
        return {**base, "status": "ok", "exact": False, "method": "planner_estimate",
                "matched": estimated,
                "warnings": base["warnings"] + [f"[estimated] {note_common}"]}

    target_matches = _agg_cfg("sample_target_matches", 10_000)
    min_matches = _agg_cfg("min_sample_matches", 100)
    pct = _sample_percent(estimated, target_matches)
    stat_list = compiled["stat_list"]
    stat_cols = ", ".join(f"{_STAT_SQL[s].format(e=compiled['target_expr'])} AS {s}" for s in stat_list)
    from_clause = compiled["from_clause"].replace(
        "FROM molecule_properties_dense d", f"FROM molecule_properties_dense d TABLESAMPLE SYSTEM ({pct})", 1)
    sql = (f"SELECT COUNT(*) AS matched, COUNT({compiled['target_expr']}) AS value_count, {stat_cols}\n"
           f"{from_clause}\nWHERE {compiled['where_sql']}")
    try:
        out = db.run_select(sql, params=compiled["params"], conn=conn, timeout_ms=timeout_ms, max_rows=1)
    except psycopg.Error:
        return None
    if not out["rows"]:
        return None
    sampled, value_count, *stat_vals = out["rows"][0]
    if not sampled or sampled < min_matches:
        return None
    raw = {k: (round(v, 6) if isinstance(v, (int, float)) else v)
           for k, v in zip(stat_list, stat_vals)}
    if "std" in raw:
        raw["stddev"] = raw.pop("std")
    return {**base, "status": "ok", "exact": False, "method": "sample",
            "property": compiled["target_code"],
            "unit": properties.display_unit(compiled["target_unit"]) or compiled["target_unit"],
            "matched": estimated, "sampled": sampled, "value_count": value_count,
            "sample_percent": round(pct, 4),
            "requested_stats": compiled.get("requested_stats"), **raw,
            "warnings": base["warnings"] + [
                f"[estimated from a sample] {note_common} The statistics above were computed on a random "
                f"{pct:.3g}% sample of the database in which {sampled:,} molecules matched; treat them as "
                "estimates with sampling error, and say so."]}


def aggregate_molecules(spec: dict, config_path=None, timeout_ms: int = db.DEFAULT_TIMEOUT_MS) -> dict[str, Any]:
    """Compile and run an aggregate spec over the whole matching population.

Returns the count and, when a property is named, its mean, minimum, maximum, median and
standard deviation, or only the subset named in the spec. Read-only and exact: the SQL
aggregate sees every matching row, so this is not an estimate taken from a LIMIT.
    """
    _reject_qualitative_expr(spec)
    spec, qual_notes, qual_warnings = resolve_qualitative_filters(spec, config_path=config_path)
    sane = sanity.check_spec(spec)
    soft = list(sane.get("warnings") or []) + qual_warnings
    if sane.get("status") == "impossible":
        return {"status": "impossible", "reasons": sane["reasons"], "notes": [], "warnings": soft,
                "caveat": PREDICTED_CAVEAT, "sql": None, "params": []}

    compiled = compile_aggregate(spec)
    if compiled["status"] != "ok":
        return {**compiled, "notes": qual_notes + list(compiled.get("notes") or []),
                "warnings": list(compiled["warnings"]) + soft, "caveat": PREDICTED_CAVEAT}

    base = {"sql": compiled["sql"], "params": compiled["params"],
            "notes": qual_notes + compiled["notes"],
            "warnings": list(compiled["warnings"]) + soft, "caveat": PREDICTED_CAVEAT}

    exact_max = _agg_cfg("exact_max_rows", 1_000_000)
    exactness = {"exact": True, "method": "sql_aggregate"}
    conn = None
    estimated = None
    try:
        conn = db.get_connection(config_path=config_path, timeout_ms=timeout_ms)
        if compiled.get("similarity_threshold") is not None:
            thr = float(compiled["similarity_threshold"])
            with conn.cursor() as cur:
                cur.execute(f"SET rdkit.tanimoto_threshold = {thr};")

        profile_info = scale.resolve(config_path=config_path, conn=conn)
        if compiled.get("approx_groups"):
            r = _aggregate_streamed_exact(conn, spec, compiled, base, profile_info, timeout_ms)
            if r is not None:
                return r

        estimated = _estimate_matched(conn, compiled, timeout_ms=5_000)
        structural = bool(compiled.get("approx_groups")) or compiled.get("need_mol")
        if (profile_info or {}).get("profile") == scale.BOUNDED and structural:
            if estimated is not None:
                r = _aggregate_estimated(conn, compiled, base, estimated, timeout_ms=10_000)
                if r is not None:
                    return r
            return {**base, "status": "too_broad", "exact": False,
                    "matched": estimated,
                    "warnings": base["warnings"] + [
                        "[too broad] A structural (functional-group/substructure) condition combined with this "
                        "many matches cannot be aggregated on a database this large — an exact aggregate has to "
                        "re-check the structure for every matching row. "
                        + (f"About {estimated:,} molecules match. " if estimated else "")
                        + "Add a selective property condition (a narrow range) so the population is small enough, "
                        "or use search_molecules and inspect the molecules directly."]}
        if estimated is not None and estimated > exact_max:
            r = _aggregate_estimated(conn, compiled, base, estimated, timeout_ms)
            if r is not None:
                return r

        out = db.run_select(compiled["sql"], params=compiled["params"], conn=conn,
                            timeout_ms=timeout_ms, max_rows=1)
    except psycopg.errors.QueryCanceled:
        if estimated is not None and conn is not None:
            try:
                r = _aggregate_estimated(conn, compiled, base, estimated, timeout_ms=10_000)
            except Exception:
                r = None
            if r is not None:
                r["warnings"] = r["warnings"] + [
                    f"(the exact aggregate was attempted first and did not finish within "
                    f"{timeout_ms/1000:.0f}s)"]
                return r
        return {**base, "status": "timeout",
                "warnings": base["warnings"] + [
                    f"The query did not finish within {timeout_ms/1000:.0f}s. An exact aggregate must scan every "
                    "matching row (no candidate-pool cap), so overly broad conditions can be slower than an "
                    "equivalent search_molecules call. Narrow the conditions to be more selective (so an index is "
                    "used) and try again."]}
    except psycopg.Error as e:
        return {**base, "status": "db_error",
                "warnings": base["warnings"] + [f"DB error: {type(e).__name__}: {e}"]}
    finally:
        if conn is not None:
            conn.close()

    if compiled.get("count_only"):
        matched = out["rows"][0][0] if out["rows"] else 0
        if not matched:
            return {**base, **exactness, "status": "no_matches", "matched": 0}
        return {**base, **exactness, "status": "ok", "matched": matched}

    stat_list = compiled["stat_list"]
    row = out["rows"][0] if out["rows"] else [0, 0] + [None] * len(stat_list)
    matched, value_count, *stat_vals = row
    raw = dict(zip(stat_list, stat_vals))
    warnings = list(base["warnings"])

    if not matched:
        return {**base, **exactness, "status": "no_matches", "warnings": warnings,
                "property": compiled["target_code"], "matched": 0}

    target_unit, display_unit = compiled["target_unit"], compiled.get("display_unit")
    std_val = raw.pop("std", None)
    unit_out = target_unit
    if display_unit and display_unit != units.normalize_unit(target_unit):
        for k in raw:
            if raw[k] is not None:
                try:
                    raw[k] = units.convert(float(raw[k]), target_unit, display_unit)
                except units.UnitError:
                    pass
        if std_val is not None:
            try:
                std_val = units.convert_delta(float(std_val), target_unit, display_unit)
            except units.UnitError:
                pass
        unit_out = display_unit
        base["notes"] = base["notes"] + [f"{compiled['target_code']}: shown in {display_unit} (requested unit)"]

    for k in raw:
        if isinstance(raw[k], (int, float)):
            raw[k] = round(raw[k], 6)
    if isinstance(std_val, (int, float)):
        std_val = round(std_val, 6)
    if "std" in stat_list:
        raw["stddev"] = std_val

    if value_count < matched:
        warnings.append(f"{matched - value_count} of the {matched} matching molecules have no predicted value for "
                        f"{compiled['target_code']} (excluded from the computed statistics).")

    return {**base, **exactness, "status": "ok", "property": compiled["target_code"],
            "unit": properties.display_unit(unit_out) or unit_out,
            "matched": matched, "value_count": value_count,
            "requested_stats": compiled.get("requested_stats"),
            "warnings": warnings, **raw}
