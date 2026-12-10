# -*- coding: utf-8 -*-
"""Derive the unit a formula produces, and convert a user's threshold into that unit.

The unit is derived by dimensional analysis rather than assumed, so that paired conversions
cancel as they should:

    J/mol divided by g/mol gives J/g, and J/g equals kJ/kg, because the J to kJ in the
    numerator and the g to kg in the denominator cancel.

The threshold is then converted into whatever unit the formula actually produces.
"""

from __future__ import annotations

import ast
import re

from . import properties

_ATOM: dict[str, tuple[float, dict[str, int]]] = {
    "J": (1.0, {"J": 1}), "mJ": (1e-3, {"J": 1}), "kJ": (1e3, {"J": 1}),
    "MJ": (1e6, {"J": 1}), "GJ": (1e9, {"J": 1}),
    "cal": (4.184, {"J": 1}), "kcal": (4184.0, {"J": 1}), "Mcal": (4.184e6, {"J": 1}),
    "erg": (1e-7, {"J": 1}), "Btu": (1055.06, {"J": 1}),
    "eV": (1.0, {"eV": 1}), "meV": (1e-3, {"eV": 1}), "keV": (1e3, {"eV": 1}),
    "g": (1.0, {"g": 1}), "kg": (1e3, {"g": 1}), "mg": (1e-3, {"g": 1}),
    "ug": (1e-6, {"g": 1}), "ng": (1e-9, {"g": 1}), "t": (1e6, {"g": 1}),
    "Da": (1.0, {"g": 1}), "amu": (1.0, {"g": 1}),
    "mol": (1.0, {"mol": 1}), "mmol": (1e-3, {"mol": 1}), "umol": (1e-6, {"mol": 1}),
    "nmol": (1e-9, {"mol": 1}), "kmol": (1e3, {"mol": 1}),
    "K": (1.0, {"K": 1}), "mK": (1e-3, {"K": 1}),
    "m": (1e2, {"cm": 1}), "cm": (1.0, {"cm": 1}), "mm": (1e-1, {"cm": 1}),
    "um": (1e-4, {"cm": 1}), "nm": (1e-7, {"cm": 1}), "pm": (1e-10, {"cm": 1}),
    "A": (1e-8, {"cm": 1}),
    "L": (1e3, {"cm": 3}), "mL": (1.0, {"cm": 3}), "uL": (1e-3, {"cm": 3}),
    "dL": (1e2, {"cm": 3}),
    "atm": (1.0, {"atm": 1}), "bar": (0.986923, {"atm": 1}),
    "Pa": (9.86923e-6, {"atm": 1}), "kPa": (9.86923e-3, {"atm": 1}),
    "MPa": (9.86923, {"atm": 1}), "mmHg": (1.0 / 760.0, {"atm": 1}),
    "torr": (1.0 / 760.0, {"atm": 1}), "psi": (1.0 / 14.6959, {"atm": 1}),
    "M": (1e-3, {"mol": 1, "cm": -3}), "mM": (1e-6, {"mol": 1, "cm": -3}),
    "uM": (1e-9, {"mol": 1, "cm": -3}), "nM": (1e-12, {"mol": 1, "cm": -3}),
    "s": (1.0, {"s": 1}), "ms": (1e-3, {"s": 1}), "min": (60.0, {"s": 1}),
    "h": (3600.0, {"s": 1}),
    "Debye": (1.0, {"Debye": 1}), "D": (1.0, {"Debye": 1}),
    "-": (1.0, {}), "": (1.0, {}), "1": (1.0, {}),
}
_CANON_NAME = {"J": "J", "g": "g", "mol": "mol", "K": "K", "cm": "cm",
               "s": "s", "eV": "eV", "atm": "atm", "Debye": "Debye"}
_CELSIUS = {"C", "degC", "°C"}
_ABS_ZERO = 273.15


class DimError(ValueError):
    """Dimensional analysis or conversion failed. Never swallow this: the caller raises it as a
hard error, because a silently wrong unit is worse than no answer.
    """


def _norm_atom(tok: str) -> str:
    return {"Å": "A", "㎝": "cm", "μ": "u", "µm": "um", "μm": "um", "µL": "uL",
            "μL": "uL", "µg": "ug", "μg": "ug", "µM": "uM", "μM": "uM",
            "µmol": "umol", "μmol": "umol"}.get(tok.strip(), tok.strip())


def parse_unit(text: str) -> tuple[float, dict[str, int]]:
    """Parse a unit such as 'J/(K*mol)', 'kcal/mol', 'g/cm3' or 'A^2' into a multiplier and its
dimensions. Raises DimError for anything unrecognised.
    """
    s = (text or "").strip()
    if not s or s == "-":
        return 1.0, {}
    if s in _CELSIUS:
        raise DimError("celsius is an offset scale; it has no multiplicative dimension")
    toks = re.findall(r"[A-Za-zÅ°]+|\^?-?\d+|[*/()]", s.replace("·", "*").replace("×", "*"))
    pos = 0

    def atom() -> tuple[float, dict[str, int]]:
        nonlocal pos
        if pos >= len(toks):
            raise DimError(f"unexpected end of unit: {text!r}")
        t = toks[pos]
        if t == "(":
            pos += 1
            v = expr()
            if pos >= len(toks) or toks[pos] != ")":
                raise DimError(f"unbalanced parentheses in unit: {text!r}")
            pos += 1
        else:
            pos += 1
            name = t
            if pos < len(toks) and re.fullmatch(r"\d+", toks[pos]) and (name + toks[pos]) in _ATOM:
                name = name + toks[pos]; pos += 1
            key = _norm_atom(name)
            if key not in _ATOM:
                raise DimError(f"unknown unit symbol {name!r} in {text!r}")
            v = (_ATOM[key][0], dict(_ATOM[key][1]))
        if pos < len(toks) and (toks[pos].startswith("^") or re.fullmatch(r"-?\d+", toks[pos])):
            e = int(toks[pos].lstrip("^")); pos += 1
            v = (v[0] ** e, {k: x * e for k, x in v[1].items()})
        return v

    def expr() -> tuple[float, dict[str, int]]:
        nonlocal pos
        sc, dm = atom()
        while pos < len(toks) and toks[pos] in ("*", "/"):
            op = toks[pos]; pos += 1
            s2, d2 = atom()
            if op == "*":
                sc *= s2
                for k, v in d2.items():
                    dm[k] = dm.get(k, 0) + v
            else:
                sc /= s2
                for k, v in d2.items():
                    dm[k] = dm.get(k, 0) - v
        return sc, {k: v for k, v in dm.items() if v}

    sc, dm = expr()
    if pos != len(toks):
        raise DimError(f"could not parse unit {text!r}")
    return sc, dm


def format_dims(dims: dict[str, int]) -> str:
    """Render dimensions for display, e.g. {'J': 1, 'g': -1} as 'J/g'."""
    if not dims:
        return "-"
    num = [(_CANON_NAME.get(k, k), e) for k, e in sorted(dims.items()) if e > 0]
    den = [(_CANON_NAME.get(k, k), -e) for k, e in sorted(dims.items()) if e < 0]
    def part(xs):
        return "*".join(n if e == 1 else f"{n}^{e}" for n, e in xs)
    if not num:
        return "1/" + (part(den) if len(den) == 1 else f"({part(den)})")
    if not den:
        return part(num)
    return part(num) + "/" + (part(den) if len(den) == 1 else f"({part(den)})")


class _Q:
    """One piece of a formula.

scale is the factor taking the value computed from stored numbers to the canonical unit. A
literal always has a scale of 1, because a bare number is the same in both unit systems.

const holds a literal's value, used only to recognise the 273.15 idiom.
    """
    __slots__ = ("scale", "dims", "celsius", "absolute_t", "const", "named", "lits")

    def __init__(self, scale, dims, celsius=False, absolute_t=False, const=None,
                 named=False, lits=()):
        self.scale, self.dims = scale, dict(dims)
        self.celsius, self.absolute_t = celsius, absolute_t
        self.const, self.named, self.lits = const, named, tuple(lits)


def column_scale(code: str) -> float:
    """Multiplier taking a stored value to its canonical unit. parse_expression embeds this in the
SQL.
    """
    meta = properties.PROPERTIES.get(code)
    if meta is None:
        raise DimError(f"{code!r} is not one of the stored columns")
    u = (meta.get("db_unit") or "-").strip()
    if u in _CELSIUS:
        return 1.0
    return parse_unit(u)[0]


def _column_q(code: str) -> _Q:
    meta = properties.PROPERTIES.get(code)
    if meta is None:
        raise DimError(f"{code!r} is not one of the stored columns")
    u = (meta.get("db_unit") or "-").strip()
    if u in _CELSIUS:
        return _Q(1.0, {"K": 1}, celsius=True)
    return _Q(1.0, parse_unit(u)[1])


def _walk(node) -> _Q:
    if isinstance(node, ast.Expression):
        return _walk(node.body)
    if isinstance(node, ast.Constant):
        if not isinstance(node.value, (int, float)) or isinstance(node.value, bool):
            raise DimError("only numbers are allowed as literals")
        return _Q(1.0, {}, const=float(node.value))
    if isinstance(node, ast.Name):
        if node.id in properties.EXPR_STRUCT_TERMS:
            return _Q(1.0, {})
        const = properties.EXPR_CONSTANTS.get(node.id)
        if const is not None:
            sc, dm = parse_unit(const[1])
            return _Q(sc, dm, const=float(const[0]), named=True)
        return _column_q(node.id)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        q = _walk(node.operand)
        if q.celsius:
            raise DimError("a Celsius column cannot be negated")
        return _Q(-q.scale if isinstance(node.op, ast.USub) else q.scale, q.dims)
    if isinstance(node, ast.BinOp):
        op = node.op
        if isinstance(op, (ast.Add, ast.Sub)):
            a, b = _walk(node.left), _walk(node.right)
            if a.celsius and b.const is not None and abs(b.const - _ABS_ZERO) < 1e-6 \
                    and isinstance(op, ast.Add):
                return _Q(1.0, {"K": 1}, absolute_t=True)
            if b.celsius and a.const is not None and abs(a.const - _ABS_ZERO) < 1e-6 \
                    and isinstance(op, ast.Add):
                return _Q(1.0, {"K": 1}, absolute_t=True)
            if a.celsius and b.celsius and isinstance(op, ast.Sub):
                return _Q(1.0, {"K": 1})
            if a.celsius or b.celsius:
                raise DimError("a Celsius column may only appear as (col + 273.15) or as a "
                               "difference of two Celsius columns; it is an offset scale and "
                               "cannot be multiplied, divided, or added to anything else")
            if a.dims != b.dims:
                raise DimError(f"cannot add/subtract {format_dims(a.dims)} and {format_dims(b.dims)}")
            if abs(a.scale - b.scale) > 1e-12 * max(1.0, abs(a.scale)):
                raise DimError("both sides of + / - must be on the same scale")
            return _Q(a.scale, a.dims, lits=a.lits + b.lits)
        a, b = _walk(node.left), _walk(node.right)
        if (a.celsius or b.celsius) and not isinstance(op, ast.Pow):
            raise DimError("a Celsius column cannot be multiplied or divided; write "
                           "(col + 273.15) to get an absolute temperature first")
        _lit = lambda q: (() if q.const is None or q.named
                          or abs(abs(q.const) - 1.0) < 1e-12 else (q.const,))
        if isinstance(op, ast.Mult):
            d = dict(a.dims)
            for k, v in b.dims.items():
                d[k] = d.get(k, 0) + v
            return _Q(a.scale * b.scale, {k: v for k, v in d.items() if v},
                      lits=a.lits + b.lits + _lit(a) + _lit(b))
        if isinstance(op, ast.Div):
            d = dict(a.dims)
            for k, v in b.dims.items():
                d[k] = d.get(k, 0) - v
            return _Q(a.scale / b.scale, {k: v for k, v in d.items() if v},
                      lits=a.lits + b.lits + _lit(a) + _lit(b))
        if isinstance(op, ast.Pow):
            if not (isinstance(node.right, ast.Constant) and isinstance(node.right.value, int)):
                raise DimError("an exponent must be an integer literal")
            e = node.right.value
            return _Q(a.scale ** e, {k: v * e for k, v in a.dims.items() if v * e})
        raise DimError(f"operator {type(op).__name__} is not allowed")
    if isinstance(node, ast.Call):
        fn = getattr(node.func, "id", None)
        if fn not in properties.EXPR_FUNCTIONS or len(node.args) != 1:
            raise DimError(f"{fn}() is not an allowed one-argument function")
        q = _walk(node.args[0])
        if q.celsius:
            raise DimError("a Celsius column cannot go inside a function; write (col + 273.15)")
        if fn == "abs":
            return _Q(q.scale, q.dims, lits=q.lits)
        if fn == "sqrt":
            if any(e % 2 for e in q.dims.values()):
                raise DimError(f"sqrt() needs a quantity whose dimensions are all even powers; "
                               f"its argument is {format_dims(q.dims)}")
            return _Q(q.scale ** 0.5, {k: e // 2 for k, e in q.dims.items() if e},
                      lits=q.lits)
        if q.dims:
            raise DimError(f"{fn}() needs a dimensionless argument, but its argument is "
                           f"{format_dims(q.dims)}")
        return _Q(1.0, {}, lits=q.lits)
    raise DimError(f"{type(node).__name__} is not allowed in a formula")


def analyze(expr_text: str) -> dict:
    """Analyse a formula, returning its scale, dimensions, unit and whether it is an absolute
temperature. Raises DimError if the formula cannot be resolved.
    """
    try:
        tree = ast.parse((expr_text or "").strip(), mode="eval")
    except SyntaxError as e:
        raise DimError(f"could not parse the formula: {e.msg}") from e
    q = _walk(tree)
    if q.celsius:
        raise DimError("the formula's result is a bare Celsius column; write (col + 273.15) "
                       "if you meant an absolute temperature")
    return {"status": "ok", "scale": q.scale, "dims": q.dims,
            "unit": format_dims(q.dims), "absolute_t": q.absolute_t,
            "scaling_literals": list(q.lits)}


def threshold_in_formula_units(value: float, unit_text: str, info: dict) -> dict:
    """Convert a threshold the user gave in one unit into the number the formula produces.

Returns the converted value with the unit it came from, the unit the formula yields and the
factor applied. Raises DimError when the two units cannot be reconciled.
    """
    u = (unit_text or "").strip()
    if u in _CELSIUS:
        if info["dims"] != {"K": 1}:
            raise DimError(f"a threshold in °C cannot apply to a formula in {info['unit']}")
        v = float(value) + _ABS_ZERO if info["absolute_t"] else float(value)
        return {"value": v / info["scale"], "from_unit": "C",
                "formula_unit": "K" + ("" if info["absolute_t"] else " (span)"), "factor": 1.0}
    sc_u, dm_u = parse_unit(u)
    if dm_u != info["dims"]:
        raise DimError(f"the threshold is in {u} ({format_dims(dm_u)}) but the formula produces "
                       f"{info['unit']}; they are different quantities")
    factor = sc_u / info["scale"]
    return {"value": float(value) * factor, "from_unit": u,
            "formula_unit": info["unit"], "factor": factor}
