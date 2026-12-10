"""aggregate_molecules -- exact aggregate statistics over everything matching a condition."""

from __future__ import annotations

from ..domain import search
from .registry import tool
from .schemas import PROPERTY_FILTERS_SCHEMA, STRUCTURE_FILTERS_SCHEMA


@tool(
    name="aggregate_molecules",
    description=(
        "Compute exact statistics AMONG molecules matching conditions (property/structure/similarity filters, "
        "same syntax as search_molecules) over the FULL matching population in the DB — not a preview of a few "
        "rows. Two modes: (1) give 'property' to get count, mean, min, max, median, standard deviation of that "
        "property among the matches — use whenever the question asks for an average/min/max/median/stddev/"
        "distribution 'of molecules that ...'. (2) OMIT 'property' to get just the exact COUNT of how many "
        "molecules satisfy the conditions — use whenever the question asks 'how many molecules ...'/'the number "
        "of substances that ...'. Do NOT use search_molecules's rowcount for a count — the number of rows "
        "that come back is capped and is not the true total. "
        "In mode 1, if you already know exactly which statistic(s) the question asks for, name them in 'stats' "
        "(e.g. [\"median\"]) instead of leaving it out — this returns only that value (cheaper: median needs a "
        "sort the others don't) and gives your final answer an unambiguous number to be checked against. Leaving "
        "'stats' out still works and returns all of them, as before. "
        "For the UNCONDITIONAL distribution/count of a property across the whole DB (no filter at all), use "
        "get_property_info instead — it is a cheaper precomputed lookup. "
        "count_filters/path_filters and similarity-sort are NOT supported here (they rely on row-level RDKit "
        "post-processing over a bounded candidate pool, which cannot be combined with an exact full-population "
        "aggregate); use search_molecules for those and inspect the matches directly. "
        "As in search_molecules, put the unit the user stated as-is into a filter's unit field (the "
        "conversion is done for you);  the optional top-level 'unit' controls the unit the RESULT is reported in (mode 1 only)."
        "\nStatus values this tool can return. 'ok': the aggregate was computed (exact/matched say whether it is exact or estimated). 'no_matches': no molecule satisfied the conditions, so there was nothing to aggregate - note that search_molecules reports the same fact as 'ok' with an empty results list. 'too_broad': too many molecules match for an exact aggregate over a structural condition at this scale. 'unsupported': that property is not stored in this DB - a name that matched nothing counts as this too, and the result then carries a 'hint' naming the closest known properties. (An unrecognized entry in stats does NOT do this - it is dropped with a warning and the status stays 'ok'.) 'derived_pending': a derived property's base properties are missing on this DB, so its filter could not be compiled. 'impossible': the conditions contradict each other. 'timeout' and 'db_error': as for search_molecules."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "property": {"type": "string",
                         "description": "the property (or computable derived property) to aggregate, e.g. bp, "
                                        "boiling point, mw, logP. OMIT this for a plain count of matches (no "
                                        "mean/min/max/median/stddev computed, just the count)."},
            "stats": {"type": "array", "items": {"type": "string",
                                                 "enum": ["mean", "min", "max", "median", "std"]},
                     "description": "which statistic(s) to compute, matching exactly what the question asks "
                                    "(e.g. [\"median\"] for a median-only question, [\"min\",\"max\"] for a range). "
                                    "Optional — omit to get all five as before. Only used when 'property' is given."},
            "unit": {"type": "string",
                     "description": "unit to report the result (mean/min/max/median/stddev) in. Optional; defaults "
                                    "to the DB unit. Not supported for derived properties or when 'property' is omitted."},
            "property_filters": PROPERTY_FILTERS_SCHEMA,
            "structure_filters": STRUCTURE_FILTERS_SCHEMA,
            "similarity": {
                "type": "object",
                "description": "molecular similarity (Tanimoto, Morgan) condition. One of name or smiles. "
                               "(similarity.sort is not applicable here and is ignored.)",
                "properties": {
                    "name": {"type": "string", "description": "reference molecule name (e.g. quinoline)"},
                    "smiles": {"type": "string", "description": "reference molecule SMILES"},
                    "threshold": {"type": "number", "default": 0.5,
                                  "description": "minimum similarity (0~1). Values below ~0.2 are raised to 0.2 "
                                                  "regardless (too low to prune the similarity index "
                                                  "meaningfully)."},
                },
            },
        },
    },
)
def aggregate_molecules(property=None, unit=None, stats=None, property_filters=None, structure_filters=None,
                        similarity=None, temperature=None):
    spec = {"property": property, "unit": unit,
            "property_filters": property_filters or [], "structure_filters": structure_filters or []}
    if stats:
        spec["stats"] = stats
    if similarity:
        spec["similarity"] = similarity
    if temperature is not None:
        spec["temperature"] = temperature
    return search.aggregate_molecules(spec)
