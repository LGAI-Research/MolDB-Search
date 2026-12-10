"""Deterministic sanity and contradiction pre-check.

A spec that is physically impossible or self-contradictory is caught here with zero database
and model round trips, so the agent can answer honestly that no such molecule exists, and say
why. Validation is the harness's deterministic job, and this pass runs once before search.

- Only top-level AND conditions are inspected: entries of property_filters / structure_filters
  that carry no or_tag. A contradiction inside an or_tag (an OR alternative) only invalidates
  that one branch and does not make the whole spec impossible, so those are skipped.
- So that a bug here can never block a search, internal exceptions are swallowed and the spec
  passes as ok. This is the conservative choice.

Returns {"status": "ok", "warnings": [...]} or
{"status": "impossible", "reasons": [...], "warnings": [...]}.
"""

from __future__ import annotations

from . import properties, structure, units

_SUBSET_PARENT = {
    "fluorine": "halogen", "chlorine": "halogen",
    "bromine": "halogen", "iodine": "halogen",
    "benzene_ring": "aromatic_ring",
    "sulfonic_acid": "sulfone",
    "alcohol": "hydroxyl",
}

_GROUP_REQUIRES = {
    "fluorine": {"F"}, "chlorine": {"Cl"}, "bromine": {"Br"}, "iodine": {"I"},
    "sulfur": {"S"}, "sulfone": {"S"}, "sulfonic_acid": {"S", "O"},
    "nitro": {"N", "O"}, "amine": {"N"}, "amide": {"N", "O"},
    "carboxyl": {"C", "O"}, "ester": {"C", "O"}, "ether": {"O"},
    "hydroxyl": {"O"}, "alcohol": {"C", "O"},
    "ketone": {"C", "O"}, "aldehyde": {"C", "O"},
}
_HALOGENS = {"F", "Cl", "Br", "I"}

_LO = ("ge", "gte", ">=", "gt", ">")


def check_spec(spec: dict) -> dict:
    """Check a spec deterministically for physical and logical contradictions."""
    reasons: list[str] = []
    warnings: list[str] = []
    try:
        _check_property_bounds(spec, reasons)
        _check_structure(spec, reasons)
        _check_density(spec, warnings)
    except Exception:
        return {"status": "ok", "warnings": warnings}
    if reasons:
        return {"status": "impossible", "reasons": reasons, "warnings": warnings}
    return {"status": "ok", "warnings": warnings}


def _check_property_bounds(spec: dict, reasons: list[str]) -> None:
    """Check for a lower bound above the upper bound on the same property, and for a temperature upper bound below absolute zero (0 K).

    Strict boundaries are honored: mw > 500 together with mw <= 500 is a contradiction even though
    the two bounds are equal, because one side is strict (> or <).
    """
    bounds: dict[str, list] = {}
    for pf in spec.get("property_filters") or []:
        if pf.get("or_tag"):
            continue
        r = properties.resolve_property(pf.get("property"))
        if r.get("status") != "ok":
            continue
        code = r["code"]
        op = str(pf.get("op") or "").lower()
        unit = pf.get("unit")
        unit2 = pf.get("unit2") or unit
        quantity = r.get("quantity")

        def conv(v, u):
            if v is None:
                return None
            if u and quantity:
                try:
                    return units.convert(float(v), u, r["db_unit"])
                except Exception:
                    return float(v)
            return float(v)

        v1, v2 = conv(pf.get("value"), unit), conv(pf.get("value2"), unit2)
        lo = hi = None
        lo_strict = hi_strict = False
        if op in ("ge", "gte", ">="):
            lo = v1
        elif op in ("gt", ">"):
            lo, lo_strict = v1, True
        elif op in ("le", "lte", "<="):
            hi = v1
        elif op in ("lt", "<"):
            hi, hi_strict = v1, True
        elif op in ("eq", "=", "=="):
            lo = hi = v1
        elif op == "between" and v1 is not None and v2 is not None:
            lo, hi = sorted([v1, v2])

        b = bounds.setdefault(code, [None, False, None, False])
        if lo is not None:
            if b[0] is None or lo > b[0]:
                b[0], b[1] = lo, lo_strict
            elif lo == b[0] and lo_strict:
                b[1] = True
        if hi is not None:
            if b[2] is None or hi < b[2]:
                b[2], b[3] = hi, hi_strict
            elif hi == b[2] and hi_strict:
                b[3] = True

        if quantity == "temperature" and hi is not None:
            try:
                hiK = units.convert(hi, r["db_unit"], "K")
                if hiK < 0 or (hi_strict and hiK <= 0):
                    reasons.append(
                        f"{r['name']} upper bound is {'at or below' if hi_strict else 'below'} absolute zero (0K) "
                        f"({hiK:.2f} K), which is physically impossible")
            except Exception:
                pass

    for code, (lo, lo_strict, hi, hi_strict) in bounds.items():
        if lo is not None and hi is not None and (lo > hi or (lo == hi and (lo_strict or hi_strict))):
            rel = ">" if lo > hi else "≥/≤ boundary exclusive"
            reasons.append(
                f"{properties.PROPERTIES[code]['name']} range contradiction: lower bound {lo:g} {rel} upper bound {hi:g}")


def _check_structure(spec: dict, reasons: list[str]) -> None:
    """Check for a functional group that is both required and excluded, for subset conflicts, and for conflicting element composition."""
    present: dict[str, set] = {}   # group code -> {True/False}
    allowed: set[str] | None = None
    for sf in spec.get("structure_filters") or []:
        if sf.get("or_tag"):
            continue
        if sf.get("elements_only"):
            allowed = {str(e).strip().capitalize() for e in sf["elements_only"]}
            continue
        g = sf.get("group")
        if not g:
            continue
        rg = structure.resolve_group(g)
        code = rg["group"] if rg.get("status") == "ok" else str(g).strip().lower()
        present.setdefault(code, set()).add(bool(sf.get("present", True)))

    for g, s in present.items():
        if True in s and False in s:
            reasons.append(f"Functional group '{g}' is required to be both included and excluded (contradiction)")

    for child, parent in _SUBSET_PARENT.items():
        if True in present.get(child, set()) and False in present.get(parent, set()):
            reasons.append(f"Requiring '{child}' to be included while requiring '{parent}' to be excluded "
                           f"(contradiction: {child} ⊂ {parent})")

    if allowed is not None:
        for g, s in present.items():
            if True not in s:
                continue
            req = _GROUP_REQUIRES.get(g)
            if req and not req.issubset(allowed):
                miss = ",".join(sorted(req - allowed))
                reasons.append(f"Restricting elements to only {','.join(sorted(allowed))} while requiring "
                               f"'{g}' (required elements {miss}) to be included (contradiction)")
            if g == "halogen" and not (_HALOGENS & allowed):
                reasons.append(f"Restricting elements to only {','.join(sorted(allowed))} while requiring "
                               f"a halogen to be included (contradiction)")


def _check_density(spec: dict, warnings: list[str]) -> None:
    """Raise a soft warning, never a block, when the density of an organic compound is unrealistically large."""
    for pf in spec.get("property_filters") or []:
        if pf.get("or_tag"):
            continue
        r = properties.resolve_property(pf.get("property"))
        if r.get("status") != "ok" or r["code"] != "ds":
            continue
        op = str(pf.get("op") or "").lower()
        if op not in _LO:
            continue
        try:
            unit = pf.get("unit")
            v = units.convert(float(pf.get("value")), unit, "g/cm3") if unit else float(pf.get("value"))
        except Exception:
            continue
        if v is not None and v >= 5:
            warnings.append(f"A density of {v:g} g/cm³ or higher is unrealistic for organic compounds "
                            f"(most are < 2). The result may be 0 rows.")
