"""Condition schema fragments shared by search_molecules and aggregate_molecules.

Property and structure filters mean exactly the same thing in both tools, because both
compile through the same helpers. The schema is declared once and imported by both, so the
two cannot drift apart.

A condition may carry an optional or_tag. Conditions sharing a tag are combined with OR;
everything else is combined with AND.
"""

from __future__ import annotations

OR_TAG_FIELD = {
    "type": "string",
    "description": "Optional OR-group tag. Two or more conditions that share the same or_tag value are "
                   "combined with OR instead of AND; that OR-group is then AND-ed with everything else "
                   "(property_filters and structure_filters conditions can share a tag across the two "
                   "arrays). Omit for a normal AND condition (the default, and the common case). "
                   "e.g. 'ester or carboxyl' -> two structure_filters items, both or_tag=\"g1\". "
                   "Use a different tag string for each independent OR requirement in the same call "
                   "(e.g. \"g1\", \"g2\", ...).",
}

PROPERTY_FILTERS_SCHEMA = {
    "type": "array",
    "description": "Property-range conditions (AND-combined by default — see or_tag on each item to OR "
                   "two or more together). E.g. boiling point >= 120 °C.",
    "items": {
        "type": "object",
        "properties": {
            "property": {"type": "string",
                         "description": "Property name or code (e.g. bp, boiling point, mw, molecular weight, hba)"},
            "expr": {"type": "string",
                     "description": "A formula over the stored property columns, INSTEAD OF "
                                    "'property'. Use it for a quantity that is not a stored "
                                    "property column -- 12 or more hydrogen-bond sites in "
                                    "total = [{\"expr\":\"hba + hbd\",\"op\":\"ge\",\"value\":12}] -- "
                                    "or for a condition that relates properties to each other "
                                    "rather than bounding one of them -- at least 3 more acceptors "
                                    "than donors = [{\"expr\":\"hba - hbd\",\"op\":\"ge\",\"value\":3}] "
                                    "(a sum, a difference or a ratio of columns all work). "
                                    "Property codes, numbers, parentheses and + - * / ** only -- "
                                    "not a property NAME from the derived list (write that formula "
                                    "out instead). WRITE THE RAW COLUMNS ONLY -- no unit-conversion "
                                    "factors. Each column enters in the unit it is stored in (the "
                                    "'## Supported properties' says which), and the harness works out "
                                    "what unit your arithmetic produces. Put the threshold in "
                                    "'value' with the unit the request used in 'unit' (e.g. "
                                    "value=90, unit=\"cm^3/mol\") and the harness converts it into "
                                    "the formula's own numbers for you; it tells you in a note what "
                                    "it worked out. If you also put a conversion factor in the "
                                    "formula the call is rejected, because the conversion would be "
                                    "applied twice. Omit 'unit' only if you mean the value to be "
                                    "taken in the formula's own numbers, unconverted. The computed "
                                    "value comes back as a result column."},
            "op": {"type": "string",
                   "enum": ["ge", "le", "gt", "lt", "eq", "between",
                            "low", "very_low", "high", "very_high"],
                   "description": "ge=at least, le=at most, gt=greater than, lt=less than, eq=equal, "
                                  "between=range. "
                                  "The last four are QUALITATIVE and give the DIRECTION only - use them "
                                  "when the user states a requirement with no number ('low "
                                  "polarizability', 'highly water-soluble', 'high melting point', 'low pKa'). "
                                  "No threshold is invented for you. Pass your own THRESHOLD "
                                  "in 'value' alongside the qualitative op: the word fixes the direction, "
                                  "your threshold fixes the cut. If you leave 'value' out, nothing is "
                                  "filtered and the call comes back with the range this property actually "
                                  "spans among the molecules satisfying your OTHER conditions, for you to "
                                  "choose from - which costs a round trip. Decide the threshold from what "
                                  "the stated use requires; a position in this database's distribution is "
                                  "not a physical statement. This is how a wordless requirement becomes a "
                                  "CONDITION - do NOT express it as sort, which filters nothing."},
            "value": {"type": "number",
                      "description": "the threshold. Needed for every op, including the qualitative ones "
                                     "(low/very_low/high/very_high) - there the qualitative word gives the "
                                     "direction and this number gives the cut. Omitting it does not get "
                                     "one picked for you: the search does not run and you are handed the "
                                     "property's observed range instead."},
            "value2": {"type": "number", "description": "upper bound when between"},
            "unit": {"type": "string",
                     "description": "user unit of value (lower bound/single value) (e.g. K, F, C, kPa, atm, g/L, Da). If omitted, assumed to be the DB unit."},
            "unit2": {"type": "string",
                      "description": "unit of the between upper bound value2. Use only when the two bounds have different units "
                                     "(e.g. 'between 300 K and 330 °F' -> value=300,unit=K, value2=330,unit2=F). "
                                     "If omitted, assumed the same unit as unit."},
            "or_tag": OR_TAG_FIELD,
        },
        "required": ["op"],
    },
}

STRUCTURE_FILTERS_SCHEMA = {
    "type": "array",
    "description": "Structure conditions (AND-combined by default — see or_tag on each item to OR two or "
                   "more together). One of group (functional group name), smarts (direct), element (a "
                   "single element's presence/absence), isotope, or elements_only (whole-molecule allowed-"
                   "element list — see its own description, this is a different, stronger condition than "
                   "element). present=false means exclude.",
    "items": {
        "type": "object",
        "properties": {
            "group": {"type": "string",
                      "description": "functional group name (e.g. ester, carboxyl, sulfone, ether, "
                                     "halogen, aromatic_ring, fused_ring, transition_metal)"},
            "smarts": {"type": "string", "description": "SMARTS pattern. Try 'group' FIRST - if the catalog has a name for what you mean, use that name. Write a SMARTS here only when 'group' cannot give you what you want: no listed name fits, or what you need is a shape rather than a kind of substance. The two are not interchangeable and can select different molecules."},
            "element": {"type": "string",
                        "description": "a single element symbol (e.g. \"O\") to require present (default) or "
                                       "absent (present=false). Use this for 'no oxygen' / 'must contain "
                                       "sulfur' style conditions. Do NOT use elements_only for this — "
                                       "elements_only restricts the WHOLE molecule to only its listed "
                                       "elements, a much stronger and different condition."},
            "isotope": {"type": "object",
                        "description": "isotope-inclusion condition. The SMARTS is generated and validated for you. "
                                       "e.g. carbon-13={\"element\":\"C\",\"mass\":13}, deuterium={\"element\":\"H\",\"mass\":2}. "
                                       "BOTH FIELDS ARE OPTIONAL and an omitted one means 'any': "
                                       "{\"element\":\"C\"} is any isotope label on carbon, and {} is any isotope "
                                       "label at all. So 'exclude everything that is isotopically labelled' is "
                                       "{\"isotope\": {}, \"present\": false} — do not try to list the nuclides, "
                                       "there are thousands of them.",
                        "properties": {
                            "element": {"type": "string", "description": "element symbol (e.g. C, H, N, O). Omit for any element."},
                            "mass": {"type": "integer", "description": "mass number (e.g. 13, 2, 15). Omit for any mass number."},
                        }},
            "elements_only": {"type": "array", "items": {"type": "string"},
                              "description": "whole-molecule restriction: every atom in the molecule must be "
                                             "one of these elements (e.g. [\"C\",\"H\",\"O\"]) — for a "
                                             "'molecular formula' condition, combined with per-element "
                                             "count_filters. This is NOT how to say 'excludes/requires one "
                                             "element' — use `element` for that instead. present=false here "
                                             "means at least one atom outside this list is present (rarely "
                                             "what you want)."},
            "present": {"type": "boolean", "default": True,
                        "description": "true=include, false=exclude"},
            "or_tag": OR_TAG_FIELD,
        },
    },
}
