"""search_molecules -- the main search tool."""

from __future__ import annotations

from ..domain import properties, search, units
from .registry import rows_as_dicts, tool
from .schemas import OR_TAG_FIELD, PROPERTY_FILTERS_SCHEMA, STRUCTURE_FILTERS_SCHEMA


def _convert_results(results: list, display_units: dict) -> None:
    for code, to_unit in display_units.items():
        meta = properties.PROPERTIES.get(code)
        if not meta or not meta.get("db_unit"):
            continue
        db_unit, std_col = meta["db_unit"], f"{code}_std"
        for row in results:
            v = row.get(code)
            if isinstance(v, (int, float)):
                try:
                    row[code] = round(units.convert(v, db_unit, to_unit), 6)
                except units.UnitError:
                    pass
            sv = row.get(std_col)
            if isinstance(sv, (int, float)):
                try:
                    row[std_col] = round(units.convert_delta(sv, db_unit, to_unit), 6)
                except units.UnitError:
                    pass


@tool(
    name="search_molecules",
    description=(
        "Search the molecular property DB (~110 million, all values AI-predicted) for molecules matching conditions. "
        "You can combine property-range filters, functional-group include/exclude, and molecular similarity. "
        "For a value's unit, put the user's unit in as-is; result values come back in that same unit "
        "(see the units map). "
        "For 'at least one of' (OR) among conditions, give two or more of them the same or_tag (see that field); "
        "for 'top-k by ... order' use sort; "
        "for a 'count' of functional groups/elements/chiral centers (N or more, etc.) use count_filters; "
        "for the 'number of atoms between' two functional groups (exact/at-least/at-most/range, element-restricted) use path_filters. "
        "Results come with the executed SQL, the applied conversion note, warnings, and the prediction-value caveat. "
        "Every search result carries 'result_scope': 'complete' means these are all the molecules that satisfy "
        "the conditions; 'partial' means the search stopped early - including when it stopped at a 'limit' you "
        "set - so more of them exist; 'unknown' means completeness could not be determined. Report it, and never "
        "narrow the conditions to make a result look complete."
        '\nStatus values this tool can return. \'ok\': the search ran and the rows it found are in results (an empty results list is a real outcome - nothing matched - not a failure). \'qualitative_pending\': a "low"/"high" condition arrived without a number, so NOTHING was filtered on that condition. \'derived_pending\': a derived property\'s base properties are missing on this DB, so its filter could not be compiled and no search ran. \'impossible\': the conditions contradict each other, so no search ran. \'timeout\': the query passed its time limit. \'db_error\': the database rejected or failed the query.'
    ),
    input_schema={
        "type": "object",
        "properties": {
            "property_filters": PROPERTY_FILTERS_SCHEMA,
            "structure_filters": STRUCTURE_FILTERS_SCHEMA,
            "count_filters": {
                "type": "array",
                "description": "count conditions (post-processing). Use for count constraints like 'N or more'. Each item is one of "
                               "group (functional group name, same catalog as structure_filters), smarts (direct pattern), "
                               "element (atom count of an element, e.g. C), isotope (isotope-atom count), "
                               "feature ('chiral_centers'|'r_center'|'s_center'|'e_bond'|'z_bond'|'rings'|'aromatic_rings') "
                               "+ op + value. "
                               "e.g. 2+ disulfide groups = [{\"group\":\"disulfide\",\"op\":\"ge\",\"value\":2}]; "
                               "3+ aromatic ring carbons that carry no hydrogen = "
                               "[{\"smarts\":\"[cX3H0]\",\"op\":\"ge\",\"value\":3}] - a shape the catalog has "
                               "no name for, which is when 'smarts' is the field to use; "
                               "3+ nitrogen-15 labels = [{\"isotope\":{\"element\":\"N\",\"mass\":15},\"op\":\"ge\",\"value\":3}]; "
                               "has an R-configured stereocenter = [{\"feature\":\"r_center\",\"op\":\"ge\",\"value\":1}]. "
                               "Note: for a LOWER bound (ge/gt/eq>=1/between) on a group, smarts, element or isotope "
                               "the 'at least one present' index anchor is derived for you — repeating that "
                               "same condition in structure_filters adds nothing. Combining with another index "
                               "condition (property/functional group) is what helps for an UPPER bound (le/lt) and for "
                               "'feature' conditions, which have no substructure to anchor on. Either way count_filters "
                               "may stand alone rather than being rejected; a standalone count-only search is a bounded "
                               "scan, not a full-database guarantee, so say so if asked. "
                               "or_tag ORs two or more count_filters together (only with each other, not with "
                               "property_filters/structure_filters) — no SQL index anchor in that case, so it is slower.",
                "items": {
                    "type": "object",
                    "properties": {
                        "group": {"type": "string",
                                  "description": "functional group name to count occurrences of (e.g. ester, hydroxyl, sulfone; "
                                                 "same catalog as structure_filters.group)"},
                        "smarts": {"type": "string", "description": "substructure SMARTS to count. Try 'group' FIRST and use this only when 'group' cannot give you what you want; the two are not interchangeable and can give a different count."},
                        "element": {"type": "string", "description": "element symbol to count (e.g. C, N)"},
                        "isotope": {"type": "object",
                                    "description": "count isotope-labelled atoms. "
                                                   "e.g. deuterium={\"element\":\"H\",\"mass\":2}, carbon-13={\"element\":\"C\",\"mass\":13}. "
                                                   "Both fields are optional and an omitted one means 'any': "
                                                   "{\"element\":\"C\"} counts any isotope label on carbon, {} counts "
                                                   "every isotope-labelled atom.",
                                    "properties": {
                                        "element": {"type": "string", "description": "element symbol (e.g. C, H, N, O). Omit for any element."},
                                        "mass": {"type": "integer", "description": "mass number (e.g. 13, 2, 15). Omit for any mass number."},
                                    }},
                        "feature": {"type": "string",
                                    "enum": ["chiral_centers", "r_center", "s_center", "e_bond", "z_bond",
                                             "rings", "aromatic_rings"],
                                    "description": "chiral_centers=count of defined (R/S-assigned) stereocenters "
                                                    "(unassigned ones are not counted); r_center/s_center=count "
                                                    "of stereocenters specifically assigned R or S; "
                                                    "e_bond/z_bond=count of double bonds specifically configured "
                                                    "E (trans) or Z (cis). All four depend on the molecule's SMILES "
                                                    "actually carrying stereo notation (@/@@, /\\\\) — many DB "
                                                    "entries have none, so these can under-recall; state this "
                                                    "limitation if asked."},
                        "op": {"type": "string", "enum": ["ge", "le", "gt", "lt", "eq", "between"]},
                        "value": {"type": "number"},
                        "value2": {"type": "number", "description": "between upper bound"},
                        "or_tag": OR_TAG_FIELD,
                    },
                    "required": ["op", "value"],
                },
            },
            "path_filters": {
                "type": "array",
                "description": "condition on the 'number of atoms on the shortest path' between two functional groups (post-processing). "
                               "Unlike linker SMARTS which only does 'exactly N', this precisely judges at-least/at-most/range (op) and "
                               "path element restriction (elements). Each item is group_a·group_b "
                               "(functional group names; direct spec via smarts_a·smarts_b) + op + value. "
                               "e.g. 7+ atoms between sulfone and carbamate = "
                               "[{\"group_a\":\"sulfone\",\"group_b\":\"carbamate\",\"op\":\"ge\",\"value\":7}]. "
                               "**value counts ONLY the atoms strictly in between; neither group's own "
                               "atoms are counted.** Worked example: in the chain A-x-x-x-B, where A and B are the "
                               "two matched groups, value=3 - the three x atoms, not 4 and not 5. So when a request "
                               "states how many atoms (or carbons) separate the two groups, that number IS value: do "
                               "not add or subtract the group atoms. For a span, op=\"between\" with value=N and "
                               "value2=M covers N..M inclusive. "
                               "To restrict path atoms to C·Si·N, use elements=[\"C\",\"Si\",\"N\"]. "
                               "Anchored on candidates where both groups exist, so it is fast "
                               "(or_tag ORs two or more path_filters together — only with each other — and drops the anchor).",
                "items": {
                    "type": "object",
                    "properties": {
                        "group_a": {"type": "string", "description": "first functional group name (e.g. sulfone)"},
                        "group_b": {"type": "string", "description": "second functional group name (e.g. carboxyl)"},
                        "smarts_a": {"type": "string", "description": "SMARTS for this endpoint. Try 'group_a' FIRST and use this only when 'group_a' cannot give you what you want; the two are not interchangeable."},
                        "smarts_b": {"type": "string", "description": "SMARTS for this endpoint. Try 'group_b' FIRST and use this only when 'group_b' cannot give you what you want; the two are not interchangeable."},
                        "op": {"type": "string", "enum": ["ge", "le", "gt", "lt", "eq", "between"],
                               "description": "ge=at least, le=at most, eq=exactly, between=range(value~value2)"},
                        "value": {"type": "number", "description": "number of atoms between"},
                        "value2": {"type": "number", "description": "between upper bound"},
                        "elements": {"type": "array", "items": {"type": "string"},
                                     "description": "restrict the path's intermediate atoms to only these elements (e.g. [\"C\",\"Si\",\"N\"])"},
                        "or_tag": OR_TAG_FIELD,
                    },
                    "required": ["op", "value"],
                },
            },
            "similarity": {
                "type": "object",
                "description": "molecular similarity (Tanimoto, Morgan) condition. One of name or smiles.",
                "properties": {
                    "name": {"type": "string", "description": "reference molecule name (e.g. quinoline)"},
                    "smiles": {"type": "string", "description": "reference molecule SMILES"},
                    "threshold": {"type": "number", "default": 0.5,
                                  "description": "minimum similarity (0~1). Values below ~0.2 are raised to 0.2 "
                                                  "regardless (too low to prune the similarity index "
                                                  "meaningfully) — lower it gradually if underfilled, not to 0."},
                    "sort": {"type": "boolean", "default": False,
                             "description": "sort by similarity (can be slow at large scale)"},
                },
            },
            "sort": {
                "type": "object",
                "description": "Ordering only, for a question that actually asks for a ranking or a top-N "
                               "('the 10 with the smallest collision cross section'). A sort FILTERS NOTHING: a "
                               "requirement stated in words ('low polarizability') must go into "
                               "property_filters with a qualitative op instead, or it is silently lost. "
                               "Only one sort key is supported. Scope: on a DB small enough to enumerate "
                               "this is the true top-k; on a large DB the scan can stop early and it is then "
                               "the top-k of the rows that were reached. A sort also makes the search cost more, because the search can no "
                               "longer stop as soon as it has enough matches - it must see candidates before "
                               "it can rank them.",
                "properties": {
                    "property": {"type": "string", "description": "property to sort by (e.g. dk, mw)"},
                    "direction": {"type": "string", "enum": ["asc", "desc"],
                                  "description": "asc=ascending (lowest first), desc=descending"},
                },
            },
            "limit": {"type": "integer",
                      "description": "number of results. Put a number only when the request limits HOW MANY MOLECULES it wants back. "
                                     "A number that belongs to a condition ON each molecule must not go here: an atom count, a "
                                     "functional-group count, a property bound say which molecules qualify, not how many to show. "
                                     "If the request puts no number on the size of the answer, omit this field — a default cap applies. "
                                     "Requesting a number larger than the default cap can make the query slow."},
        },
    },
)
def search_molecules(property_filters=None, structure_filters=None,
                     count_filters=None, path_filters=None, similarity=None, sort=None, limit=None,
                     temperature=None, seed=None, on_page=None, max_results=None):
    spec = {"property_filters": property_filters or [],
            "structure_filters": structure_filters or []}
    if limit is not None:
        spec["limit"] = limit
    if count_filters:
        spec["count_filters"] = count_filters
    if path_filters:
        spec["path_filters"] = path_filters
    if similarity:
        spec["similarity"] = similarity
    if sort:
        spec["sort"] = sort
    if temperature is not None:
        spec["temperature"] = temperature
    r = search.search_molecules(spec, seed=seed, on_page=on_page, max_results=max_results)
    display_units = r.get("display_units") or {}
    results = rows_as_dicts(r["columns"], r["rows"])
    _convert_results(results, display_units)
    notes = list(r["notes"])
    if display_units:
        pairs = ", ".join(f"{c}={properties.display_unit(u) or u}" for c, u in display_units.items())
        notes.append(f"Result value units: {pairs} (converted to the user's question units for display; _std in the same units)")
    _ex = (r.get("completeness") or {}).get("exhaustive")
    if _ex is None and r.get("status") == "ok":
        _ex = not r.get("truncated")
    _scope = "complete" if _ex is True else ("partial" if _ex is False else "unknown")
    out = {
        "status": r.get("status"),
        "result_scope": _scope,
        "rowcount": r["rowcount"], "truncated": r["truncated"],
        "results": results,
        "units": properties.units_for_columns(r["columns"], display_units),
        "notes": notes, "warnings": r["warnings"],
        "caveat": r["caveat"], "sql": r["sql"],
    }
    if r.get("reasons"):
        out["reasons"] = r["reasons"]
    if r.get("completeness"):
        out["completeness"] = r["completeness"]
    return out
