"""Property dictionary, units, distribution statistics and derived properties.

The dense property table's columns are mapped to the names people actually use, each with
its storage unit and the physical quantity that unit belongs to, which is what lets
units.py convert a user's threshold into the stored unit.

Distribution statistics (min, max, median, percentiles) say how far out a value sits, which is
an indirect reading of how much to trust a prediction. They are exposed to the model, which may
consult them when it chooses a threshold itself.

A derived property is a formula over base columns. If every base column exists it can be
computed; if one is missing the request is answered as unsupported rather than silently
returning something else.
"""

from __future__ import annotations

import ast
import difflib
import re
from typing import Any

import psycopg

PROPERTIES: dict[str, dict[str, Any]] = {
    "mw":  {"name": "Molecular Weight", "db_unit": "g/mol", "quantity": "molar_mass", "kind": "numeric",
            "aliases": ["mw", "molecular weight", "분자량", "몰질량", "molar mass"]},
    "bp":  {"name": "Boiling Point", "db_unit": "C", "quantity": "temperature", "kind": "numeric",
            "aliases": ["bp", "boiling point", "끓는점", "비등점", "비점"]},
    "mp":  {"name": "Melting Point", "db_unit": "C", "quantity": "temperature", "kind": "numeric",
            "aliases": ["mp", "melting point", "녹는점", "용융점", "융점"]},
    "ct":  {"name": "Critical Temperature", "db_unit": "K", "quantity": "temperature", "kind": "numeric",
            "aliases": ["ct", "critical temperature", "임계온도", "임계 온도"]},
    "vp":  {"name": "Vapor Pressure", "db_unit": "atm", "quantity": "pressure", "kind": "numeric",
            "aliases": ["vp", "vapor pressure", "vapour pressure", "증기압", "증기 압력"]},
    "ds":  {"name": "Density", "db_unit": "g/cm3", "quantity": "density", "kind": "numeric",
            "aliases": ["ds", "density", "밀도", "비중"]},
    "lf":  {"name": "Lower Flammability Limit Temperature", "db_unit": "C", "quantity": "temperature", "kind": "numeric",
            "aliases": ["lf", "lower flammability limit", "lower flammability limit temperature",
                          "lfl temperature", "인화 하한", "연소 하한 온도"]},
    "dk":  {"name": "Dielectric Constant", "db_unit": None, "quantity": None, "kind": "numeric",
            "aliases": ["dk", "dielectric constant", "유전상수", "유전율", "relative permittivity"]},
    "lp":  {"name": "LogP", "db_unit": None, "quantity": None, "kind": "numeric",
            "aliases": ["lp", "logp", "log p", "octanol-water partition"]},
    "ld":  {"name": "LogD (pH 7.4)", "db_unit": None, "quantity": None, "kind": "numeric",
            "aliases": ["ld", "logd", "log d"]},
    "psa": {"name": "Polar Surface Area", "db_unit": "A^2", "quantity": "area", "kind": "numeric",
            "aliases": ["psa", "tpsa", "polar surface area", "극성 표면적"]},
    "hba": {"name": "H-bond Acceptors", "db_unit": None, "quantity": None, "kind": "count",
            "aliases": ["hba", "h-bond acceptors", "hydrogen bond acceptors", "수소결합 수용체", "수소 결합 수용체"]},
    "hbd": {"name": "H-bond Donors", "db_unit": None, "quantity": None, "kind": "count",
            "aliases": ["hbd", "h-bond donors", "hydrogen bond donors", "수소결합 공여체", "수소 결합 주개"]},
    "rb":  {"name": "Rotatable Bonds", "db_unit": None, "quantity": None, "kind": "count",
            "aliases": ["rb", "rotatable bonds", "회전 가능 결합", "회전가능결합"]},
    "aa":  {"name": "Aromatic Atoms", "db_unit": None, "quantity": None, "kind": "count",
            "aliases": ["aa", "aromatic atoms", "방향족 원자", "방향족 원자 수"]},
    "f":   {"name": "Fluorine Atoms", "db_unit": None, "quantity": None, "kind": "count",
            "aliases": ["f", "fluorine atoms", "fluorine count", "불소 개수", "플루오린 개수", "불소 원자 수"]},
    "s":   {"name": "Sulfur Atoms", "db_unit": None, "quantity": None, "kind": "count",
            "aliases": ["s", "sulfur atoms", "sulphur atoms", "황 개수", "황 원자 수"]},
    "ws":  {"name": "Water Solubility", "db_unit": "mol/L", "quantity": "concentration", "kind": "numeric",
            "aliases": ["ws", "water solubility", "수용해도", "용해도"]},
    "dm":  {"name": "Dipole Moment", "db_unit": "Debye", "quantity": None, "kind": "numeric",
            "aliases": ["dm", "dipole moment", "쌍극자 모멘트"]},
    "hf":  {"name": "Hydration Free Energy", "db_unit": "kcal/mol", "quantity": "molar_energy", "kind": "numeric",
            "aliases": ["hf", "hydration free energy", "수화 자유에너지"]},
    "ip":  {"name": "Ionization Potential", "db_unit": "eV", "quantity": "molar_energy", "kind": "numeric",
            "aliases": ["ip", "ionization potential", "이온화 퍼텐셜", "이온화 에너지"]},
    "hv":  {"name": "Heat of Vaporization", "db_unit": "kJ/mol", "quantity": "molar_energy", "kind": "numeric",
            "aliases": ["hv", "heat of vaporization", "기화열", "증발열"]},
    "pka": {"name": "pKa", "db_unit": None, "quantity": None, "kind": "numeric",
            "aliases": ["pka", "산 해리 상수"]},
    "pol": {"name": "Polarizability", "db_unit": "A^3", "quantity": "molecular_volume", "kind": "numeric",
            "aliases": ["pol", "polarizability", "분극률"]},
    "aw":  {"name": "Absorbance lambda-max", "db_unit": "nm", "quantity": "wavelength", "kind": "numeric",
            "aliases": ["aw", "absorbance", "lambda max", "최대 흡수 파장"]},
    "hc":  {"name": "Heat of Combustion", "db_unit": "kcal/mol", "quantity": "molar_energy", "kind": "numeric",
            "aliases": ["hc", "heat of combustion", "연소열"]},
    "hm":  {"name": "HOMO", "db_unit": "eV", "quantity": "molar_energy", "kind": "numeric",
            "aliases": ["hm", "homo", "최고 점유 분자 오비탈"]},
    "lm":  {"name": "LUMO", "db_unit": "eV", "quantity": "molar_energy", "kind": "numeric",
            "aliases": ["lm", "lumo", "최저 비점유 분자 오비탈"]},
    "cpl": {"name": "Heat Capacity (liquid)", "db_unit": "cal/(K*mol)", "quantity": "molar_heat_capacity", "kind": "numeric",
            "aliases": ["cpl", "heat capacity liquid", "액체 열용량"]},
    "cpg": {"name": "Heat Capacity (gas)", "db_unit": "cal/(K*mol)", "quantity": "molar_heat_capacity", "kind": "numeric",
            "aliases": ["cpg", "heat capacity gas", "기체 열용량"]},
    "cps": {"name": "Heat Capacity (solid)", "db_unit": "cal/(K*mol)", "quantity": "molar_heat_capacity", "kind": "numeric",
            "aliases": ["cps", "heat capacity solid", "고체 열용량"]},
    "mvl": {"name": "Molar Volume (liquid)", "db_unit": "cm^3/mol", "quantity": "molar_volume", "kind": "numeric",
            "aliases": ["mvl", "molar volume liquid", "액체 몰부피"]},
    "mvs": {"name": "Molar Volume (solid)", "db_unit": "cm^3/mol", "quantity": "molar_volume", "kind": "numeric",
            "aliases": ["mvs", "molar volume solid", "고체 몰부피"]},
    "ccs": {"name": "Collision Cross Section", "db_unit": "A^2", "quantity": "area", "kind": "numeric",
            "aliases": ["ccs", "collision cross section", "충돌 단면적"]},
    "sle": {"name": "Entropy of Fusion (solid->liquid)", "db_unit": "J/(K*mol)", "quantity": "molar_heat_capacity", "kind": "numeric",
            "aliases": ["sle", "phase change entropy", "entropy of fusion", "fusion entropy",
                        "melting entropy", "융해 엔트로피", "상전이 엔트로피"]},
    "cmc": {"name": "Critical Micelle Concentration", "db_unit": "M", "quantity": "concentration", "kind": "numeric",
            "aliases": ["cmc", "critical micelle concentration", "임계 미셀 농도"]},
    "mec": {"name": "Molar Extinction Coefficient", "db_unit": "L/(mol*cm)", "quantity": "molar_absorptivity", "kind": "numeric",
            "aliases": ["mec", "molar extinction coefficient", "몰 흡광 계수"]},
    "as":  {"name": "Abraham S", "db_unit": None, "quantity": None, "kind": "numeric",
            "aliases": ["as", "abraham s"]},
}

_ALIAS_TO_CODE: dict[str, str] = {}
for _code, _meta in PROPERTIES.items():
    _ALIAS_TO_CODE[_code] = _code
    for _a in _meta["aliases"]:
        _ALIAS_TO_CODE[_a.lower()] = _code

DERIVED: dict[str, dict[str, Any]] = {
    "hbond_sites": {
        "name": "Total Hydrogen-bond Sites", "unit": None,
        "formula": "hba + hbd  (acceptors plus donors; a plain count, no unit)",
        "base": ["hba", "hbd"],
        "expr": "{hba} + {hbd}",
        "aliases": ["total hydrogen-bond sites", "total h-bond sites", "hydrogen bond sites",
                    "h-bond sites", "수소결합 자리", "수소결합 사이트"],
    },
    "kinematic_viscosity": {
        "name": "Kinematic Viscosity", "unit": "cSt",
        "formula": "viscosity_dynamic(cP) / ds",
        "base": ["viscosity_dynamic", "ds"],
        "expr": "{viscosity_dynamic} / NULLIF({ds}, 0)",
        "aliases": ["kinematic viscosity", "동점도"],
    },
}

SIZE_BIAS_DIRECTION: dict[str, str] = {
    "mw": "desc", "psa": "desc", "hba": "desc", "hbd": "desc", "rb": "desc", "aa": "desc",
    "f": "desc", "s": "desc", "hv": "desc", "hc": "desc", "pol": "desc", "ccs": "desc",
    "cpl": "desc", "cpg": "desc", "cps": "desc", "mvl": "desc", "mvs": "desc",
    "sle": "desc", "mec": "desc",
    "vp": "asc", "ws": "asc", "cmc": "asc",
}


def size_bias_note(code: str, direction: str, context: str = "sort") -> str | None:
    """One line stating that a sort or threshold leans towards large molecules, or None.

direction is 'asc' or 'desc': the sort direction, or for a threshold which tail is kept
(le keeps the small side, ge the large side). context selects the wording and is 'sort' or
'threshold'.
    """
    want = SIZE_BIAS_DIRECTION.get(code)
    if not want or want != str(direction or "").lower():
        return None
    meta = PROPERTIES.get(code) or {}
    kind = ("grows with molecular size (extensive)" if want == "desc"
            else "falls as molecular size grows")
    what = (f"ordering it {want} puts the largest molecules on top" if context == "sort"
            else f"keeping only the {'high' if want == 'desc' else 'low'} tail selects for the "
                 f"largest molecules")
    return (f"[size-biased {context}] {code} ({meta.get('name', code)}) {kind}, so {what}. Unless the "
            f"question is literally about molecular size, this makes the result 'the biggest molecules' "
            f"rather than the property you named. If size is not the criterion, bound it: add an upper "
            f"limit on the size-carrying property, or use a size-normalised form of the quantity when "
            f"one exists.")


_DERIVED_ALIAS: dict[str, str] = {}
for _dk, _dm in DERIVED.items():
    _DERIVED_ALIAS[_dk] = _dk
    for _da in _dm["aliases"]:
        _DERIVED_ALIAS[_da.lower()] = _dk

NAME_RESOLVABLE: frozenset[str] = frozenset()


_UNIT_DISPLAY: dict[str, str] = {
    "C": "°C",
    "A^2": "Å²",
    "A^3": "Å³",
    "cm^3/mol": "cm³/mol",
    "cm^3/g": "cm³/g",
    "cal/(K*mol)": "cal/(K·mol)",
    "J/(K*mol)": "J/(K·mol)",
    "L/(mol*cm)": "L/(mol·cm)",
}


def human_name(code: str) -> str:
    """Turn a column code into the property name a person reads, or return the code unchanged.

Column codes never appear in text shown to the user: `vp` and `ds` are internal spellings
and the user does not see the SQL. Derived properties are looked up as well.
    """
    return (PROPERTIES.get(code, {}).get("name")
            or DERIVED.get(code, {}).get("name") or code)


def db_unit(code: str) -> "str | None":
    """Storage unit of a column, as the ASCII key used for conversion. For display, pass it
through display_unit().
    """
    return (PROPERTIES.get(code, {}).get("db_unit")
            or DERIVED.get(code, {}).get("unit"))


def display_unit(db_unit: "str | None") -> "str | None":
    """Turn a storage unit key into the unit symbol a person reads, unchanged if unmapped.

For display only -- the property table in the prompt, result headers, notes. Conversion and
column matching use the storage key.
    """
    if db_unit is None:
        return None
    return _UNIT_DISPLAY.get(db_unit, db_unit)


def units_for_columns(columns, display_units: "dict | None" = None) -> dict:
    """Unit labels for the columns of a result, carried back in the tool_result.

Identifier columns and the `_std` columns are left out. A property that was converted for the
query is labelled in the unit it was converted to; everything else in the storage unit.
    """
    du = display_units or {}
    m: dict[str, str] = {}
    for c in columns:
        if c in ("id", "smiles") or str(c).endswith("_std"):
            continue
        if c in du:
            u = display_unit(du[c]) or du[c]
        else:
            meta = PROPERTIES.get(c)
            u = display_unit(meta["db_unit"]) if meta else None
        if u:
            m[c] = u
    return m


_MENTION_EXTRA: dict[str, list[str]] = {
    "ws":  ["물에 잘 녹", "물에 녹", "수용성", "수용해도", "용해도", "water solub",
            "soluble in water", "aqueous solub"],
    "vp":  ["증기압", "휘발", "vapor pressure", "vapour pressure", "volatil"],
    "pka": ["pka", "산 해리", "산성도", "염기도"],
    "mp":  ["녹는점", "융점", "melting point"],
    "bp":  ["끓는점", "비점", "boiling point"],
    "lp":  ["logp", "log p", "분배계수", "친유성", "lipophilic", "octanol"],
    "ld":  ["logd", "log d"],
    "psa": ["극성 표면적", "polar surface", "tpsa"],
    "mw":  ["분자량", "몰질량", "molecular weight", "molar mass"],
    "ds":  ["밀도", "density"],
    "dk":  ["유전상수", "유전율", "dielectric"],
    "hv":  ["기화열", "증발열", "heat of vaporization"],
    "ct":  ["임계온도", "critical temperature"],
    "ip":  ["이온화", "ionization"],
    "dm":  ["쌍극자", "dipole"],
}


def _mention_needles() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for code, extra in _MENTION_EXTRA.items():
        out.setdefault(code, []).extend(extra)
    for code, d in list(PROPERTIES.items()) + list(DERIVED.items()):
        for a in (d.get("aliases") or []):
            if len(a) >= 3:
                out.setdefault(code, []).append(a.lower())
    return out


def mentioned_properties(text: str) -> set[str]:
    """Property codes that appear to be mentioned in a natural-language request.

The harness uses this to check that a condition the user stated actually reached the query.
    """
    if not text:
        return set()
    low = str(text).lower()
    hits: set[str] = set()
    for code, needles in _mention_needles().items():
        for n in needles:
            if not n:
                continue
            if n.isascii():
                if re.search(r"(?<![a-z0-9])" + re.escape(n) + r"(?![a-z0-9])", low):
                    hits.add(code); break
            elif n in low:
                hits.add(code); break
    return hits


_COMPUTED = {"mw", "aa", "psa", "rb", "hbd", "hba", "f", "s"}


def has_std(code: str) -> bool:
    """Whether the dense table has a <code>_std column, i.e. whether this property is predicted."""
    return code not in _COMPUTED


def category(code: str) -> str:
    """'computed' (derived from the structure) or 'predicted' (model output, has a _std column)."""
    return "computed" if code in _COMPUTED else "predicted"


def sql_column(code: str) -> str:
    """Quote a dense-table column name for use in SQL, which 'as' requires."""
    return f'"{code}"'


def derived_computable(key: str) -> bool:
    """Whether every base column a derived property needs exists in this database."""
    m = DERIVED.get(key)
    return bool(m) and all(b in PROPERTIES for b in m["base"])


def derived_sql_expr(key: str, t_ref: float | None = None) -> str | None:
    """SQL expression for a derived property, or None if it cannot be computed.

    'bandgap'         -> 'd."lm" - d."hm"'
    'specific_volume' -> '1.0 / NULLIF(d."ds", 0)'

Only a registered code is substituted into the template, so nothing arbitrary is executed.

t_ref is the reference temperature in degrees Celsius for a temperature-dependent property;
the property's own default is used when the caller gives none. It is written into the
expression rather than passed as a parameter, because it arrives through a numeric schema
field rather than as free text, and keeping it out of the parameter list means the caller
does not have to vary that list depending on whether the property is derived.
    """
    m = DERIVED.get(key)
    if not m or not m.get("expr") or not derived_computable(key):
        return None
    expr = m["expr"]
    if m.get("temp_dependent"):
        t = t_ref if t_ref is not None else m.get("default_temp", 25.0)
        expr = expr.replace("{t_ref}", repr(float(t)))
    for code in m["base"]:
        expr = expr.replace("{" + code + "}", f"d.{sql_column(code)}")
    return expr


_EXPR_BINOPS = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.Pow: "^"}
_EXPR_BRACE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_EXPR_MAX_LEN = 200


class _ExprError(ValueError):
    pass


EXPR_CONSTANTS: dict[str, tuple[float, str]] = {
    "pi": (3.141592653589793, "-"),
    "Na": (6.02214076e23, "1/mol"),
    "R": (8.314462618, "J/(K*mol)"),
}
EXPR_FUNCTIONS: dict[str, str] = {
    "sqrt": "sqrt", "exp": "exp", "ln": "ln", "log10": "log", "abs": "abs",
}

EXPR_STRUCT_TERMS: dict[str, tuple[str, str]] = {
    "atoms":          ("mol_numatoms(m.mol)",          "all atoms, hydrogens included"),
    "heavy_atoms":    ("mol_numheavyatoms(m.mol)",     "atoms except hydrogens"),
    "rings":          ("mol_numrings(m.mol)",          "number of rings"),
    "aromatic_rings": ("mol_numaromaticrings(m.mol)",  "number of aromatic rings"),
    "heteroatoms":    ("mol_numheteroatoms(m.mol)",    "atoms that are neither C nor H"),
}


def parse_expression(text: str) -> dict:
    """Parse a formula written by the model into SQL, or report why it cannot be used.

`{mw} / {ds}` and `mw / ds` are read the same way, so both the internal spelling and the
one that is easier to write are accepted. Division is wrapped in NULLIF(rhs, 0) exactly as
a registered derived property is, so dividing by zero cannot happen.

Only base columns may appear. Naming a derived property inside a formula is refused, with
its expression offered instead: allowing them to nest would hide how the reference
temperature of a temperature-dependent property propagates.

`used` carries the unit of every column involved, so the caller can tell the model which
units the calculation was actually done in.
    """
    raw = (text or "").strip()
    if not raw:
        return {"status": "error", "reason": "the expression is empty"}
    if len(raw) > _EXPR_MAX_LEN:
        return {"status": "error", "reason": f"the expression is longer than {_EXPR_MAX_LEN} characters"}
    src = _EXPR_BRACE.sub(r"\1", raw)
    try:
        tree = ast.parse(src, mode="eval")
    except SyntaxError as exc:
        return {"status": "error", "reason": f"not a valid arithmetic expression ({exc.msg})"}

    codes: list[str] = []
    struct_used: list[str] = []
    used: list[dict] = []

    def render(node) -> str:
        if isinstance(node, ast.Expression):
            return render(node.body)
        if isinstance(node, ast.BinOp):
            op = _EXPR_BINOPS.get(type(node.op))
            if op is None:
                raise _ExprError("only + - * / ** are allowed between terms")
            lhs, rhs = render(node.left), render(node.right)
            if op == "/":
                return f"({lhs} / NULLIF({rhs}, 0))"
            return f"({lhs} {op} {rhs})"
        if isinstance(node, ast.UnaryOp):
            if isinstance(node.op, ast.USub):
                return f"(-{render(node.operand)})"
            if isinstance(node.op, ast.UAdd):
                return render(node.operand)
            raise _ExprError("only a leading minus is allowed")
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise _ExprError("only numbers are allowed as literals")
            return repr(float(node.value))
        if isinstance(node, ast.Name):
            if node.id in EXPR_CONSTANTS:
                return repr(float(EXPR_CONSTANTS[node.id][0]))
            if node.id in EXPR_STRUCT_TERMS:
                if node.id not in struct_used:
                    struct_used.append(node.id)
                return EXPR_STRUCT_TERMS[node.id][0]
            r = resolve_property(node.id)
            if r.get("status") == "derived":
                raise _ExprError(f"'{node.id}' is a derived property, not a stored column — "
                                 f"write its formula instead ({r.get('formula')}), or pass it "
                                 "as 'property' without an expression")
            if r.get("status") != "ok":
                raise _ExprError(f"'{node.id}' is not a property column in this DB")
            code = r["code"]
            if code not in codes:
                codes.append(code)
                used.append({"code": code, "unit": PROPERTIES[code].get("db_unit")})
            from . import dimensions as _dim
            _sc = _dim.column_scale(code)
            if abs(_sc - 1.0) > 1e-15:
                return f"(d.{sql_column(code)} * {_sc!r})"
            return f"d.{sql_column(code)}"
        if isinstance(node, ast.Call):
            fn = getattr(node.func, "id", None)
            if fn not in EXPR_FUNCTIONS:
                raise _ExprError(
                    f"'{fn}' is not an allowed function; allowed: "
                    + ", ".join(sorted(EXPR_FUNCTIONS)))
            if len(node.args) != 1 or node.keywords:
                raise _ExprError(f"{fn}() takes exactly one argument")
            return f"{EXPR_FUNCTIONS[fn]}({render(node.args[0])})"
        raise _ExprError("only property codes, numbers, parentheses, + - * / ** , the constants "
                         + ", ".join(sorted(EXPR_CONSTANTS)) + " and the functions "
                         + ", ".join(sorted(EXPR_FUNCTIONS)) + " are allowed")

    try:
        sql = render(tree)
    except _ExprError as exc:
        return {"status": "error", "reason": str(exc)}
    if not codes and not struct_used:
        return {"status": "error",
                "reason": "the expression uses no property column and no structural count"}
    for _t in struct_used:
        used.append({"code": _t, "unit": None})
    return {"status": "ok", "sql": sql, "codes": codes, "used": used, "normalized": src,
            "needs_mol": bool(struct_used)}


_SQL_COL_RE = re.compile(r'd\."([A-Za-z0-9_]+)"')


def _canon_combine(kind: str, parts: list) -> tuple:
    flat: list = []
    for p in parts:
        if p[0] == kind:
            flat.extend(p[1])
        else:
            flat.append(p)
    nums = sorted(p[1] for p in flat if p[0] == "num")
    rest = sorted((p for p in flat if p[0] != "num"), key=repr)
    ident = 0.0 if kind == "+" else 1.0
    acc = ident
    for v in nums:
        acc = (acc + v) if kind == "+" else (acc * v)
    if kind == "*" and acc == 0.0:
        return ("num", 0.0)
    items = ([] if acc == ident else [("num", acc)]) + rest
    if not items:
        return ("num", ident)
    if len(items) == 1:
        return items[0]
    return (kind, tuple(items))


_CANON_ONE: tuple = ("num", 1.0)


def _as_ratio(key: tuple) -> tuple:
    return (key[1], key[2]) if key[0] == "/" else (key, _CANON_ONE)


def _mk_div(num: tuple, den: tuple) -> tuple:
    if den == _CANON_ONE:
        return num
    if num == den:
        return _CANON_ONE
    return ("/", num, den)


def _canon_mul(parts: list) -> tuple:
    nums, dens = [], []
    for p in parts:
        n, d = _as_ratio(p)
        nums.append(n)
        if d != _CANON_ONE:
            dens.append(d)
    return _mk_div(_canon_combine("*", nums),
                   _canon_combine("*", dens) if dens else _CANON_ONE)


def _canon_neg(key: tuple) -> tuple:
    return _canon_mul([("num", -1.0), key])


def _canon_addends(node) -> list:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _canon_addends(node.left) + _canon_addends(node.right)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Sub):
        return _canon_addends(node.left) + [_canon_neg(x) for x in _canon_addends(node.right)]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return [_canon_neg(x) for x in _canon_addends(node.operand)]
    return [_canon_node(node)]


def _canon_factors(node) -> list:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult):
        return _canon_factors(node.left) + _canon_factors(node.right)
    return [_canon_node(node)]


def _canon_node(node) -> tuple:
    if isinstance(node, ast.Expression):
        return _canon_node(node.body)
    if isinstance(node, ast.BinOp):
        if isinstance(node.op, (ast.Add, ast.Sub)):
            return _canon_combine("+", _canon_addends(node))
        if isinstance(node.op, ast.Mult):
            return _canon_mul(_canon_factors(node))
        if isinstance(node.op, ast.Div):
            ln, ld = _as_ratio(_canon_node(node.left))
            rn, rd = _as_ratio(_canon_node(node.right))
            return _mk_div(_canon_combine("*", [ln, rd]), _canon_combine("*", [ld, rn]))
        if isinstance(node.op, ast.Pow):
            return ("^", _canon_node(node.left), _canon_node(node.right))
        raise _ExprError("operator not canonicalisable")
    if isinstance(node, ast.UnaryOp):
        if isinstance(node.op, ast.USub):
            return _canon_combine("+", _canon_addends(node))
        if isinstance(node.op, ast.UAdd):
            return _canon_node(node.operand)
        raise _ExprError("unary operator not canonicalisable")
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise _ExprError("non-numeric literal")
        return ("num", float(node.value))
    if isinstance(node, ast.Name):
        return ("col", node.id)
    if isinstance(node, ast.Call):
        fn = getattr(node.func, "id", None)
        if fn is None or node.keywords:
            raise _ExprError("call not canonicalisable")
        args = [_canon_node(a) for a in node.args]
        if fn.lower() == "nullif" and len(args) == 2 and args[1] == ("num", 0.0):
            return args[0]
        return ("fn", fn.lower(), tuple(args))
    raise _ExprError("node not canonicalisable")


def _canon_sql(sql: str):
    if not sql:
        return None
    s = _SQL_COL_RE.sub(r"col_\1", sql)
    s = s.replace("m.mol", "m_mol").replace("^", "**")
    try:
        return _canon_node(ast.parse(s, mode="eval"))
    except (SyntaxError, ValueError, RecursionError, _ExprError):
        return None


_DERIV_NORM: "dict[str, str] | None" = None
_DERIV_CANON: "dict[tuple, str] | None" = None


def _norm_sql(s: str) -> str:
    s = re.sub(r"\s+", "", s or "")
    while s.startswith("(") and s.endswith(")"):
        d, ok = 0, True
        for i, ch in enumerate(s):
            if ch == "(":
                d += 1
            elif ch == ")":
                d -= 1
                if d == 0 and i < len(s) - 1:
                    ok = False
                    break
        if not ok:
            break
        s = s[1:-1]
    return s


def expr_matches_derived(text: str) -> "str | None":
    """Return the key of the registered derived property a formula is equivalent to, or None.

A formula and the registered name produce the same SQL, but the labelling path looks only at
the property key, so folding the two onto one key keeps them equivalent.

The comparison is made between rendered SQL rather than source text, so spelling, bracketing
and whitespace do not matter, and the SQL is put into a canonical algebraic form first so that
a reordered multiplication still matches.
    """
    global _DERIV_NORM, _DERIV_CANON
    if not text:
        return None
    pe = parse_expression(text)
    if pe.get("status") != "ok":
        return None
    if _DERIV_NORM is None or _DERIV_CANON is None:
        _DERIV_NORM, _DERIV_CANON = {}, {}
        for k in DERIVED:
            try:
                e = derived_sql_expr(k)
            except Exception:
                e = None
            if e:
                _DERIV_NORM[_norm_sql(e)] = k
                ck = _canon_sql(e)
                if ck is not None:
                    _DERIV_CANON.setdefault(ck, k)
    hit = _DERIV_NORM.get(_norm_sql(pe["sql"]))
    if hit:
        return hit
    ck = _canon_sql(pe["sql"])
    return _DERIV_CANON.get(ck) if ck is not None else None


def list_derived() -> list[dict]:
    """Summary of every derived property: name, unit, formula, base columns, computability."""
    return [{"key": k, "name": m["name"], "unit": m["unit"], "formula": m["formula"],
             "base": m["base"], "computable": derived_computable(k)}
            for k, m in DERIVED.items()]


_PAREN_RE = re.compile(r"\s*\([^)]*\)")


def _normalize_property_query(key: str) -> str:
    return " ".join(_PAREN_RE.sub("", key).split()).strip()


def _not_a_column(name: str) -> str:
    return (f"{name} is not one of the stored columns, so it cannot be filtered by name. "
            "Do not decide here whether it can be computed: call derive_property_condition with "
            "this condition in the user's own words, or work through Step 1-4 of "
            "'## Derived properties' yourself and end with your FINAL line. If the result is a "
            "formula, send it as {\"expr\": \"<that formula>\", \"op\": ..., "
            "\"value\": <the threshold the request gave>, \"unit\": \"<the unit the request "
            "used>\"}. If it is IMPOSSIBLE, report the requirement as one you could not apply - "
            "do not put a different property in its place.")


def _lookup_property_key(key: str) -> dict[str, Any] | None:
    if key in _ALIAS_TO_CODE:
        code = _ALIAS_TO_CODE[key]
        meta = PROPERTIES[code]
        return {"status": "ok", "code": code, "column": meta_column(code), **meta}
    if key in _DERIVED_ALIAS:
        dk = _DERIVED_ALIAS[key]
        m = DERIVED[dk]
        if not derived_computable(dk):
            return {"status": "unsupported", "input": key,
                    "reason": _not_a_column(m["name"])}
        if dk not in NAME_RESOLVABLE:
            return {"status": "unsupported", "input": key,
                    "reason": _not_a_column(m["name"])}
        return {"status": "derived", "derived": dk, "name": m["name"], "unit": m["unit"],
                "formula": m["formula"], "base": m["base"], "computable": True}
    return None


def resolve_property(name_or_code: str) -> dict[str, Any]:
    """Resolve a name or code to property information, with a status saying what it is.

    'ok'          stored directly in the database
    'derived'     computed from base columns
    'unsupported' not obtainable from this database at all

The test for 'unsupported' is simply whether the database has it. A `hint` is attached only
when a close name that does exist can be suggested, so a hint means there is something worth
retrying; its absence means the property is genuinely not there.
    """
    if name_or_code is None:
        return {"status": "unsupported", "input": name_or_code,
                "reason": "No property was given."}
    key = str(name_or_code).strip().lower()
    normalized = _normalize_property_query(key)
    for candidate in dict.fromkeys([key, normalized]):
        hit = _lookup_property_key(candidate)
        if hit is not None:
            if hit.get("input") == candidate:
                hit["input"] = name_or_code
            return hit
    obtainable = list(_ALIAS_TO_CODE) + [k for k, v in _DERIVED_ALIAS.items()
                                        if v in NAME_RESOLVABLE and derived_computable(v)]
    close = difflib.get_close_matches(normalized, list(dict.fromkeys(obtainable)), n=3, cutoff=0.72)
    hint = None
    if close:
        hint = f"Not recognized. Did you mean one of: {', '.join(close)}? Otherwise check get_property_info."
    out = {"status": "unsupported", "input": name_or_code,
           "reason": _not_a_column(f"'{name_or_code}'")}
    if hint:
        out["hint"] = hint
    out["alternative"] = (
        "This DB does not store that property under any name. Whether the quantity can still be "
        "obtained here is yours to judge: the 'Derived properties' section of your instructions "
        "lists examples of quantities that are arithmetic over the stored columns, and a property "
        "filter can carry a formula of that kind in its 'expr' field. That is a possibility to "
        "weigh, not a statement that this particular quantity is obtainable. If no formula over "
        "the stored columns yields the quantity itself, it is not available here - say so, and do "
        "not put a different property in its place.")
    return out


def meta_column(code: str) -> str:
    """Dense-table column name, quoted for insertion into SQL."""
    return sql_column(code)


def list_supported() -> list[dict]:
    """Summary of every supported property."""
    return [{"code": c, "name": m["name"], "db_unit": m["db_unit"], "kind": m["kind"]}
            for c, m in PROPERTIES.items()]


_PCT_COLUMNS = ("p01_value", "p05_value", "p10_value", "p25_value", "median_value",
                "p75_value", "p90_value", "p95_value", "p99_value")
_BASE_STAT_COLUMNS = ("code", "name", "unit", "min_value", "max_value", "avg_value", "count")
_EXTRA_STAT_COLUMNS = ("stddev_value", "method", "sample_rows", "table_rows", "computed_at")
_STAT_COLS_MEMO: dict[str, tuple[str, ...] | None] = {}


def _stats_key(config_path) -> str:
    import os
    return str(config_path) if config_path else (os.environ.get("MOLDB_CONFIG") or "<default>")


def stats_columns(conn: "psycopg.Connection | None" = None,
                  config_path=None) -> tuple[str, ...]:
    """Columns this database's property_statistics table actually has, or an empty tuple."""
    key = _stats_key(config_path)
    if key in _STAT_COLS_MEMO:
        return _STAT_COLS_MEMO[key] or ()
    from . import db as _db
    cols: tuple[str, ...] = ()
    try:
        out = _db.run_select(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'property_statistics'",
            conn=conn, config_path=config_path, max_rows=200, timeout_ms=5_000)
        cols = tuple(str(r[0]) for r in out["rows"])
    except Exception:
        cols = ()
    _STAT_COLS_MEMO[key] = cols
    return cols


def reset_stats_cache() -> None:
    """Clear the cached column layout, after the database or its statistics change."""
    _STAT_COLS_MEMO.clear()


def get_statistics(code: str, conn: "psycopg.Connection | None" = None,
                   config_path=None) -> dict | None:
    """Distribution of a property from property_statistics: min, max, average, median, percentiles,
count.

Used to judge how far out a value lies, which is an indirect reading of prediction
confidence.

Derived properties are returned too when statistics for them have been recorded.
    """
    from . import db as _db

    r = resolve_property(code)
    if r["status"] == "ok":
        key = r["code"]
    elif r["status"] == "derived":
        key = r["derived"]
    else:
        return None
    have = set(stats_columns(conn=conn, config_path=config_path))
    if not have:
        return None
    want = [c for c in (_BASE_STAT_COLUMNS + _PCT_COLUMNS + _EXTRA_STAT_COLUMNS) if c in have]
    if not want:
        return None
    sql = (f"SELECT {', '.join(want)} FROM property_statistics WHERE code = %s LIMIT 1")
    out = _db.run_select(sql, params=[key], conn=conn, config_path=config_path, max_rows=1)
    if not out["rows"]:
        return None
    cols, row = out["columns"], out["rows"][0]
    return dict(zip(cols, row))


_QUALITATIVE_DEFAULTS: dict[str, dict] = {
    "very_low":  {"op": "le"},
    "low":       {"op": "le"},
    "high":      {"op": "ge"},
    "very_high": {"op": "ge"},
}
QUALITATIVE_ALIASES: dict[str, str] = {
    "low": "low", "is_low": "low", "lower": "low",
    "high": "high", "is_high": "high", "higher": "high",
    "very_low": "very_low", "verylow": "very_low", "very low": "very_low",
    "extremely_low": "very_low", "lowest": "very_low",
    "very_high": "very_high", "veryhigh": "very_high", "very high": "very_high",
    "extremely_high": "very_high", "highest": "very_high",
}


def qualitative_level(op) -> str | None:
    """Normalise a qualitative operator into one of 'low', 'very_low', 'high' or 'very_high'."""
    if not isinstance(op, str):
        return None
    return QUALITATIVE_ALIASES.get(op.strip().lower().replace("-", "_"))


def _qualitative_config(level: str) -> dict:
    from . import appconfig
    base = dict(_QUALITATIVE_DEFAULTS[level])
    node = appconfig.get("search", "qualitative", None)
    if isinstance(node, dict) and isinstance(node.get(level), dict):
        for k in ("op",):
            if node[level].get(k) is not None:
                base[k] = node[level][k]
    return base

