"""Identifier-based lookup of one particular molecule (not a search or a filter).

search.py filters for many molecules by condition. When a user instead points at one specific
molecule and asks for its properties ("the properties of CAS 64-17-5", "the properties of C(C)CO"),
the right operation is a lookup by identifier.

The molecules table carries inchikey (populated for every row) along with cas_id and cid (present
only for substances that really exist), so those serve as the lookup keys.
- A SMILES input is normalised with RDKit into a canonical form and an InChIKey, then matched on
  inchikey, which is the most robust route.
- Every value is a prediction, and the answer carries that caveat.
"""

from __future__ import annotations

from typing import Any

from rdkit import Chem, RDLogger

from . import db
from . import properties as P
from .search import PREDICTED_CAVEAT

RDLogger.DisableLog("rdApp.*")


def _as_list(x) -> list:
    """Turn a scalar, None or a list into a list, so singular and batch inputs follow one path."""
    if x is None:
        return []
    return list(x) if isinstance(x, (list, tuple, set)) else [x]


def _select_columns(properties=None, t_ref: float | None = None) -> tuple[list[str], list[str], list[str]]:
    """Build the list of SELECT columns to return.

    With `properties`, only those properties are selected (a code, a display name or a derived property
    is accepted); without it, every property is returned.
    t_ref: the reference temperature (degrees C) for a temp_dependent derived property such as
    heat_capacity -- optional, coming from the caller's 'temperature'.
    Returns (select_cols, returned_names, warnings), where returned_names is the property list for
    display.
    """
    warnings: list[str] = []
    select_extra: list[str] = []
    derived_names: list[str] = []
    if properties:
        prop_codes: list[str] = []
        for p in _as_list(properties):
            r = P.resolve_property(p)
            if r["status"] == "ok":
                if r["code"] not in prop_codes:
                    prop_codes.append(r["code"])
            elif r["status"] == "derived":
                expr = P.derived_sql_expr(r["derived"], t_ref=t_ref)
                if expr:
                    se = f"({expr}) AS {r['derived']}"
                    if se not in select_extra:
                        select_extra.append(se)
                        derived_names.append(r["derived"])
                        if P.DERIVED.get(r["derived"], {}).get("temp_dependent"):
                            resolved_t = t_ref if t_ref is not None else P.DERIVED[r["derived"]].get("default_temp", 25.0)
                            warnings.append(f"{r['derived']}: phase resolved per molecule (its own mp/bp) at "
                                           f"a {resolved_t}°C reference temperature -- pass 'temperature' to "
                                           "use a different one.")
                else:
                    warnings.append(f"[derived property not computable] {p}")
            else:
                warnings.append(f"[unknown property ignored] {p} (check with get_property_info)")
        if not prop_codes and not derived_names:
            prop_codes = list(P.PROPERTIES)
    else:
        prop_codes = list(P.PROPERTIES)

    cols = ["m.id", "m.smiles", "m.inchikey", "m.cid", "m.cas_id"] + select_extra
    for code in prop_codes:
        cols.append(f"d.{P.sql_column(code)} AS {code}")
        if P.has_std(code):
            cols.append(f'd."{code}_std" AS {code}_std')
    return cols, prop_codes + derived_names, warnings


def lookup_molecule(cas=None, smiles=None, inchikey=None, cid=None, ids=None,
                    properties=None, temperature: float | None = None,
                    config_path=None, limit: int = 200) -> dict[str, Any]:
    """Look up a molecule's stored properties by identifier -- handles both one molecule and several.

    - One molecule: a single value in cas / smiles / inchikey / cid (for example after turning a name
      into a structure).
    - Several molecules: ids (the id from a search_molecules result, the fastest and most precise route)
      or a list in any identifier field. To ask for further properties of molecules a search has already
      found, pass ids=[...] and get them all in one call.
    Every identifier field accepts either a single scalar or a list. Naming only the properties of
    interest in `properties` keeps the result compact; omitting it returns every property. temperature
    is the reference temperature (degrees C) for a temp_dependent derived property such as heat_capacity
    -- optional, defaulting to that property's default_temp. An identifier that was asked for but is not
    in the DB is reported honestly under missing. Every value is a prediction, and the caveat says so.
    """
    id_list: list[int] = []
    bad_ids: list = []
    for x in _as_list(ids):
        try:
            id_list.append(int(x))
        except (TypeError, ValueError):
            bad_ids.append(x)
    cid_list: list[int] = []
    for x in _as_list(cid):
        try:
            cid_list.append(int(x))
        except (TypeError, ValueError):
            bad_ids.append(x)
    cas_list = [str(c).strip() for c in _as_list(cas) if str(c).strip()]

    ik_from_smiles: dict[str, str] = {}
    parse_fail: list[str] = []
    for s in _as_list(smiles):
        mol = Chem.MolFromSmiles(str(s))
        if mol is None:
            parse_fail.append(s)
        else:
            ik_from_smiles[Chem.MolToInchiKey(mol)] = s
    ik_list = [str(k).strip() for k in _as_list(inchikey) if str(k).strip()]

    if not (id_list or cid_list or cas_list or ik_from_smiles or ik_list):
        return {"status": "error",
                "reason": "At least one of cas / smiles / inchikey / cid / ids is required."}

    select_cols, returned_names, warnings = _select_columns(properties, t_ref=temperature)
    if bad_ids:
        warnings.append(f"[invalid id/cid] ignored because not an integer: {bad_ids}")

    clauses: list[str] = []
    params: list = []
    if id_list:
        clauses.append("m.id = ANY(%s)")
        params.append(id_list)
    all_iks = sorted(set(ik_from_smiles) | set(ik_list))
    if all_iks:
        clauses.append("m.inchikey = ANY(%s)")
        params.append(all_iks)
    if cas_list:
        clauses.append("m.cas_id = ANY(%s)")
        params.append(cas_list)
    if cid_list:
        clauses.append("m.cid = ANY(%s)")
        params.append(cid_list)

    try:
        cap = max(1, min(int(limit), 1000))
    except (TypeError, ValueError):
        cap = 200

    sql = (f"SELECT {', '.join(select_cols)}\n"
           f"FROM molecules m JOIN molecule_properties_dense d ON d.molecule_id = m.id\n"
           f"WHERE {' OR '.join(clauses)}\nLIMIT {cap}")
    try:
        out = db.run_select(sql, params=params, config_path=config_path, max_rows=cap)
    except Exception as e:  # noqa: BLE001
        return {"status": "db_error", "reason": f"{type(e).__name__}: {e}", "sql": sql}

    rows = [dict(zip(out["columns"], r)) for r in out["rows"]]

    found_ids = {r.get("id") for r in rows}
    found_iks = {r.get("inchikey") for r in rows}
    found_cas = {r.get("cas_id") for r in rows}
    found_cids = {r.get("cid") for r in rows}
    missing: list[dict] = []
    for i in id_list:
        if i not in found_ids:
            missing.append({"kind": "id", "value": i})
    for ik, s in ik_from_smiles.items():
        if ik not in found_iks:
            missing.append({"kind": "smiles", "value": s, "inchikey": ik})
    for ik in ik_list:
        if ik not in found_iks:
            missing.append({"kind": "inchikey", "value": ik})
    for c in cas_list:
        if c not in found_cas:
            missing.append({"kind": "cas", "value": c})
    for c in cid_list:
        if c not in found_cids:
            missing.append({"kind": "cid", "value": c})
    for s in parse_fail:
        missing.append({"kind": "smiles", "value": s, "error": "SMILES parsing failed"})

    requested = (len(id_list) + len(cid_list) + len(cas_list)
                 + len(ik_from_smiles) + len(ik_list) + len(parse_fail))
    result = {"requested": requested, "count": len(rows),
              "properties_returned": returned_names,
              "results": rows,
              "units": P.units_for_columns(out["columns"]),
              "missing": missing, "warnings": warnings,
              "caveat": PREDICTED_CAVEAT}
    if rows:
        result["status"] = "ok"
    else:
        result["status"] = "not_found"
        result["reason"] = ("Could not find a molecule for the requested identifier in the DB "
                            "(it may not be a real substance or may not be included in the DB).")
    if len(rows) >= cap:
        result["truncated"] = True
        result["warnings"].append(f"The result reached the limit ({cap}) and was truncated. Raise the limit or query in batches.")
    return result


def check_existence(smiles=None, inchikeys=None, config_path=None) -> dict[str, Any]:
    """Check in a single query whether several candidates (SMILES/InChIKey) really exist in the DB.

    It is for checking whether candidates produced by transform_molecule are in the database. It returns
    existence (exists) and the identifiers only, not the full properties, which come from
    lookup_molecule. A SMILES is normalised to an InChIKey before matching, so the comparison is exact
    whether or not the input was canonical.
    """
    if isinstance(smiles, str):
        smiles = [smiles]
    if isinstance(inchikeys, str):
        inchikeys = [inchikeys]

    queries: list[dict] = []
    for s in (smiles or []):
        mol = Chem.MolFromSmiles(str(s))
        if mol is None:
            queries.append({"input": s, "kind": "smiles", "inchikey": None, "error": "SMILES parsing failed"})
        else:
            queries.append({"input": s, "kind": "smiles", "inchikey": Chem.MolToInchiKey(mol)})
    for ik in (inchikeys or []):
        queries.append({"input": ik, "kind": "inchikey", "inchikey": str(ik).strip()})
    if not queries:
        return {"status": "error", "reason": "A smiles or inchikey list is required."}

    targets = sorted({q["inchikey"] for q in queries if q.get("inchikey")})
    found: dict[str, dict] = {}
    if targets:
        sql = ("SELECT m.inchikey, m.id, m.smiles, m.cas_id, m.cid "
               "FROM molecules m WHERE m.inchikey = ANY(%s)")
        try:
            out = db.run_select(sql, params=[targets], config_path=config_path, max_rows=len(targets))
        except Exception as e:  # noqa: BLE001
            return {"status": "db_error", "reason": f"{type(e).__name__}: {e}"}
        for r in out["rows"]:
            d = dict(zip(out["columns"], r))
            found[d["inchikey"]] = d

    results = []
    for q in queries:
        hit = found.get(q["inchikey"]) if q.get("inchikey") else None
        row = {"input": q["input"], "kind": q["kind"], "inchikey": q.get("inchikey"),
               "exists": hit is not None,
               "id": hit["id"] if hit else None,
               "smiles": hit["smiles"] if hit else q["input"],
               "cas_id": hit.get("cas_id") if hit else None,
               "cid": hit.get("cid") if hit else None}
        if q.get("error"):
            row["error"] = q["error"]
        results.append(row)

    exists_count = sum(1 for r in results if r["exists"])
    return {"status": "ok", "count": len(results), "exists_count": exists_count,
            "results": results,
            "note": "Only existence and identifiers were checked. If you need properties, query each one with lookup_molecule."}
