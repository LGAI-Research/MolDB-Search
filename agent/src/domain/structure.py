"""Functional-group SMARTS library, structure-query builders, and semantic verification.

This module holds verified SMARTS for named functional groups, generates patterns for shapes
the user describes (linkers, element composition, ring size, chain class), and checks a
pattern against example molecules that should and should not match.
"""

from __future__ import annotations

import functools

import difflib
import re
from typing import Any

from rdkit import Chem, RDLogger

from .elements import ELEMENT_GROUPS
from .functional_groups_extended import EXTENDED_FUNCTIONAL_GROUPS
from . import accfg_groups
from .accfg_groups import CANONICAL_GROUPS as _ACCFG_CANONICAL_GROUPS

RDLogger.DisableLog("rdApp.*")

_TRANSITION_METALS = (
    [21, 22, 23, 24, 25, 26, 27, 28, 29, 30]      # Sc..Zn
    + [39, 40, 41, 42, 43, 44, 45, 46, 47, 48]    # Y..Cd
    + [57, 72, 73, 74, 75, 76, 77, 78, 79, 80]    # La, Hf..Hg
)

_ELEMENT_Z = {
    "H": 1, "B": 5, "C": 6, "N": 7, "O": 8, "F": 9, "P": 15, "S": 16,
    "Cl": 17, "Br": 35, "I": 53, "Si": 14, "Se": 34,
}

_ELEMENT_SYMBOLS = frozenset("""
    H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni
    Cu Zn Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe
    Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg
    Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg
    Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og
""".split())

FUNCTIONAL_GROUPS: dict[str, dict[str, Any]] = {
    "carboxyl":     {"smarts": "[CX3](=O)[OX2H1]",
                     "aliases": ["carboxyl", "carboxylic acid", "카르복실", "카르복실기", "카르복실산", "카복실"]},
    "ester":        {"smarts": "[CX3;!$([CX3](=[OX1])[OX2][CX3]=[OX1])](=[OX1])[OX2H0][#6;!$([#6]=[OX1])]",
                     "aliases": ["ester", "에스터", "에스테르", "ester group"],
                     "note": "Excludes carboxylic anhydride (a C(=O)-O-C(=O) is not a genuine ester)."},
    "ether":        {"smarts": "[#6;!$([#6]=O)][OX2][#6;!$([#6]=O)]",
                     "aliases": ["ether", "에테르", "에터"]},
    "sulfone":      {"smarts": "[SX4;$([SX4]([#6])[#6])](=[OX1])(=[OX1])",
                     "aliases": ["sulfone", "설폰", "술폰"],
                     "note": "Requires both non-oxo substituents to be carbon, so sulfonamide/sulfonic acid are excluded."},
    "sulfonic_acid":{"smarts": "[SX4](=[OX1])(=[OX1])[OX2H1]",
                     "aliases": ["sulfonic acid", "설폰산", "술폰산"]},
    "hydroxyl":     {"smarts": "[OX2H;$([O][#6]);!$([O][CX3]=[OX1])]",
                     "aliases": ["hydroxyl", "hydroxy", "수산기", "하이드록실", "-oh"],
                     "note": "Requires the O-H to sit on a carbon (excludes N-OH/S-OH/P-OH such as oxime, "
                             "hydroxylamine, sulfinic/sulfonic/phosphonic/phosphoric acid) and excludes the "
                             "carboxylic-acid -OH."},
    "alcohol":      {"smarts": "[CX4][OX2H]",
                     "aliases": ["alcohol", "알코올", "알콜"]},
    "amine":        {"smarts": "[NX3;!$(NC=O);!$(N=*);!$([NX3][CX3]=[NX2,NX3+]);!$([NX3][CX3]=[SX1]);"
                                "!$([NX3][NX2,NX3]);!$([NX3][SX4](=O)=O);!$([NX3][OX2])]",
                     "aliases": ["amine", "아민", "아미노"],
                     "note": "Excludes N belonging to amide/imine (existing) and, additionally, "
                             "guanidine/amidine/thiourea/thioamide/hydrazine/hydrazone/sulfonamide/"
                             "hydroxylamine nitrogens."},
    "amide":        {"smarts": "[NX3;!$([NX3](C(=O))C(=O))][CX3;!$([CX3](=[OX1])[OX2]);"
                                "!$([CX3]([#7])[#7])](=[OX1])",
                     "aliases": ["amide", "아마이드", "아미드"],
                     "note": "Excludes urea/carbamate (C bonded to a second N or to an ester-type O) and "
                             "imide (N bridging two carbonyls)."},
    "nitro":        {"smarts": "[$([NX3](=O)=O),$([NX3+](=O)[O-])]",
                     "aliases": ["nitro", "니트로", "나이트로"]},
    "ketone":       {"smarts": "[#6][CX3](=O)[#6]",
                     "aliases": ["ketone", "케톤"]},
    "aldehyde":     {"smarts": "[CX3H1](=O)[#6]",
                     "aliases": ["aldehyde", "알데하이드", "알데히드"]},
    "aromatic_ring":{"smarts": "[a]", "dense_col": "aa",
                     "aliases": ["aromatic ring", "aromatic", "방향족", "방향족 고리", "방향족 링", "aromatic atoms"]},
    "benzene_ring": {"smarts": "c1ccccc1",
                     "aliases": ["benzene", "벤젠", "benzene ring", "페닐"]},
    "halogen":      {"smarts": "[F,Cl,Br,I]",
                     "aliases": ["halogen", "할로겐", "할로젠"]},
    "fluorine":     {"smarts": "[#9]", "dense_col": "f",
                     "aliases": ["fluorine", "불소", "플루오린", "fluoro"]},
    "chlorine":     {"smarts": "[#17]", "aliases": ["chlorine", "염소", "chloro"]},
    "bromine":      {"smarts": "[#35]", "aliases": ["bromine", "브롬", "bromo"]},
    "iodine":       {"smarts": "[#53]", "aliases": ["iodine", "요오드", "아이오딘"]},
    "sulfur":       {"smarts": "[#16]", "dense_col": "s",
                     "aliases": ["sulfur", "sulphur", "황"]},
    "fused_ring":   {"smarts": "[R2]",
                     "aliases": ["fused ring", "fused", "융합 고리", "축합 고리", "fused rings"],
                     "note": "A molecule with an atom that belongs to two or more rings at once (fused/bridged ring)."},
    "transition_metal": {"smarts": "[" + ",".join(f"#{z}" for z in _TRANSITION_METALS) + "]",
                     "aliases": ["transition metal", "전이금속", "전이 금속"]},
    "deuterium":    {"smarts": "[2H]",
                     "aliases": ["deuterium", "중수소", "heavy hydrogen", "d atom", "2h"],
                     "note": "Deuterium (²H). The DB mol preserves isotope labels, so it matches as [2H]. "
                             "Specify other isotopes directly via smarts, e.g. [13C], [15N]."},

    "nitrile":      {"smarts": "[NX1]#[CX2]",
                     "aliases": ["nitrile", "니트릴", "나이트릴"]},
    "urea":         {"smarts": "[#7X3][#6X3](=[OX1])[#7X3]",
                     "aliases": ["urea", "요소", "우레아"]},
    "carbamate":    {"smarts": "[#7X3][#6](=[OX1])[#8X2H0]",
                     "aliases": ["carbamate", "urethane", "카바메이트", "우레탄"]},
    "guanidine":    {"smarts": "[N;v3X3,v4X4+][CX3](=[N;v3X2,v4X3+])[N;v3X3,v4X4+]",
                     "aliases": ["guanidine", "구아니딘"]},
    "thiourea":     {"smarts": "[#7X3;!$([#7][!#6])][#6X3](=[SX1])[#7X3;!$([#7][!#6])]",
                     "aliases": ["thiourea", "티오요소", "싸이오요소"]},
    "isocyanate":   {"smarts": "[NX2]=[CX2]=[OX1]",
                     "aliases": ["isocyanate", "아이소시아네이트", "이소시아네이트"]},
    "isothiocyanate": {"smarts": "[NX2]=[CX2]=[SX1]",
                     "aliases": ["isothiocyanate", "아이소싸이오시아네이트", "이소티오시아네이트"]},
    "anhydride":    {"smarts": "[CX3;$([H0][#6]),$([H1])](=[OX1])[#8X2][CX3;$([H0][#6]),$([H1])](=[OX1])",
                     "aliases": ["anhydride", "acid anhydride", "산무수물", "무수물"]},
    "lactone":      {"smarts": "[#6X3R;!$([CX3][#7])](=[OX1])[#8X2;$([*][#6])]",
                     "aliases": ["lactone", "락톤"],
                     "note": "Cyclic ester (intentionally a subset of 'ester'); excludes cyclic carbamates "
                             "(oxazolidinones)."},
    "lactam":       {"smarts": "[#6X3R;!$([CX3](=[OX1])[OX2]);!$([CX3]([#7])[#7])](=[OX1])"
                                "[#7X3;!$([#7X3]([CX3]=[OX1])[CX3]=[OX1]);$([H1]),$([H0])]",
                     "aliases": ["lactam", "락탐"],
                     "note": "Cyclic amide (intentionally a subset of 'amide'); excludes ring imides, ring "
                             "ureas, and cyclic carbamates (oxazolidinones)."},
    "imide":        {"smarts": "[#6X3;$([H0][#6]),$([H1])](=[OX1])[#7X3H0][#6X3;$([H0][#6]),$([H1])](=[OX1])",
                     "aliases": ["imide", "이미드"]},
    "amidine":      {"smarts": "[CX3;!$([CX3](~[#7])(~[#7])~[#7])](=[NX2])"
                                "[NX3;!$([NX3](=O)=O);!$([NX3+](=O)[O-])]",
                     "aliases": ["amidine", "아미딘"],
                     "note": "Excludes guanidine (a third N on the same carbon) and a coincidental nitro "
                             "substituent on the same carbon being mistaken for the amidine's basic nitrogen."},
    "thioamide":    {"smarts": "[CX3;!$([CX3](~[#7])~[#7])](=[SX1])[NX3]",
                     "aliases": ["thioamide", "티오아마이드", "싸이오아마이드"],
                     "note": "Excludes thiourea (a second N on the same carbon)."},
    "oxime":        {"smarts": "[NX2](=[CX3;$([CH2]),$([CH][#6]),$([C]([#6])[#6])])[OX2H]",
                     "aliases": ["oxime", "옥심"]},
    "hydrazone":    {"smarts": "[NX3;$([H2]),$([H1][#6]),$([H0]([#6])[#6])][NX2]=[#6]",
                     "aliases": ["hydrazone", "하이드라존"]},
    "hydrazine":    {"smarts": "[NX3;$([H2]),$([H1][#6]),$([H0]([#6])[#6])][NX3;$([H2]),$([H1][#6]),$([H0]([#6])[#6])]",
                     "aliases": ["hydrazine", "하이드라진"]},
    "hydroxylamine": {"smarts": "[NX3][OX2;$([H1])]",
                     "aliases": ["hydroxylamine", "하이드록실아민"]},
    "epoxide":      {"smarts": "[OX2r3]1[#6r3][#6r3]1",
                     "aliases": ["epoxide", "에폭사이드", "에폭시"],
                     "note": "A 3-membered cyclic ether; intentionally also matches 'ether'."},
    "acyl_halide":  {"smarts": "[CX3;$([H0][#6]),$([H1])](=[OX1])[F,Cl,Br,I]",
                     "aliases": ["acyl halide", "acid halide", "아실 할라이드", "산 할라이드"]},
    "sulfonamide":  {"smarts": "[SX4](=[OX1])(=[OX1])[#7X3]",
                     "aliases": ["sulfonamide", "설폰아마이드", "술폰아미드"]},
    "sulfinic_acid": {"smarts": "[SX3](=[OX1])[$([OX2H]),$([OX1-])]",
                     "aliases": ["sulfinic acid", "설핀산", "술핀산"]},
    "phosphonic_acid": {"smarts": "[PX4]([#6])(=[OX1])([$([OX2H]),$([OX1-])])[$([OX2H]),$([OX1-])]",
                     "aliases": ["phosphonic acid", "포스폰산"],
                     "note": "Requires a direct P-C bond, distinguishing it from phosphoric acid (all-oxygen)."},
    "phosphoric_acid": {"smarts": "[PX4D4](=[OX1])([$([OX2H]),$([OX1-])])([$([OX2H]),$([OX1-])])[$([OX2H]),$([OX1-])]",
                     "aliases": ["phosphoric acid", "인산"]},
    "acetal":       {"smarts": "[OX2]([#6;!$(C=[O,S,N])])[CX4;!$(C(O)(O)[!#6])][OX2][#6;!$(C=[O,S,N])]",
                     "aliases": ["acetal", "아세탈"],
                     "note": "Intentionally also matches 'ether' twice (two C-O-C linkages)."},
    "phenol":       {"smarts": "[OX2H;$([O][c])]",
                     "aliases": ["phenol", "페놀"],
                     "note": "Aromatic C-OH (intentionally a subset of 'hydroxyl')."},
    "disulfide":    {"smarts": "[SX2D2][SX2D2]",
                     "aliases": ["disulfide", "다이설파이드", "이황화물"]},
    "azide":        {"smarts": "[NX1]~[NX2]~[NX2,NX1]",
                     "aliases": ["azide", "아자이드", "아지드"]},
    "n_oxide":      {"smarts": "[#7X4+;!$([#7X4+](=[OX1-])=[OX1-])][OX1-]",
                     "aliases": ["n-oxide", "n oxide", "엔옥사이드", "아민 옥사이드"],
                     "note": "Excludes the nitro group (both O's on N are formally charge-separated)."},
}

_ALIAS_TO_GROUP: dict[str, str] = {}
for _g, _m in FUNCTIONAL_GROUPS.items():
    _ALIAS_TO_GROUP[_g] = _g
    for _a in _m["aliases"]:
        _ALIAS_TO_GROUP[_a.lower()] = _g

_EXT_ALIAS_TO_GROUP: dict[str, str] = {}
for _g, _m in {**EXTENDED_FUNCTIONAL_GROUPS, **ELEMENT_GROUPS}.items():
    _EXT_ALIAS_TO_GROUP[_g] = _g
    for _a in _m["aliases"]:
        _EXT_ALIAS_TO_GROUP[_a.lower()] = _g

_ALL_GROUPS: dict[str, dict[str, Any]] = {**EXTENDED_FUNCTIONAL_GROUPS, **ELEMENT_GROUPS, **FUNCTIONAL_GROUPS}
_ALL_ALIAS_TO_GROUP: dict[str, str] = {**_EXT_ALIAS_TO_GROUP, **_ALIAS_TO_GROUP}



MARKER_GROUPS: frozenset[str] = frozenset({
    "aromatic_ring", "benzene_ring", "halogen", "fluorine", "chlorine", "bromine",
    "iodine", "sulfur", "fused_ring", "transition_metal", "deuterium",
    "amine", "ether",
    "oxy", "carbonyl", "sulfanylidene", "alkene", "sulfide", "imine", "thioether",
    "sulfonyl", "thionyl", "chloride", "bromide", "fluoride", "iodide",
    "hetero_n_basic_h", "hetero_n_basic_no_h", "hetero_n_nonbasic", "hetero_o", "hetero_s",
} | frozenset(ELEMENT_GROUPS))

KNOWN_HIERARCHY: frozenset[tuple[str, str]] = frozenset({
    ("alcohol", "hydroxyl"), ("phenol", "hydroxyl"), ("hydroxyl", "alcohol"),
    ("lactone", "ester"), ("lactam", "amide"), ("amide", "lactam"),
    ("epoxide", "ether"), ("ether", "acetal"),
})

DEFERRED_OVERLAPS: frozenset[tuple[str, str]] = frozenset({
    ("lactone", "anhydride"), ("epoxide", "acetal"), ("epoxide", "ester"),
    ("lactam", "urea"), ("lactone", "carbamate"), ("lactam", "carbamate"),
})

_compiled_group_patterns: dict[str, Chem.Mol] = {}


def _compiled_patterns() -> dict[str, Chem.Mol]:
    if not _compiled_group_patterns:
        for _name, _m in _ALL_GROUPS.items():
            _patt = Chem.MolFromSmarts(_m["smarts"])
            if _patt is not None:
                _compiled_group_patterns[_name] = _patt
    return _compiled_group_patterns


def find_overriding_group(smiles: str, claimed_group: str) -> str | None:
    """Return the name of a more specific group that already covers this match, or None.

Used as a post-filter on results obtained through a group-based structure filter: the SQL
anchor is deliberately a superset, so a match may in fact belong to a narrower group. Groups
listed as markers, as a known hierarchy, or as a deferred overlap are not treated as
conflicts.

Both the core and the extended group tables are searched. Extended SMARTS come from the
source catalogue unchanged, so overlaps between them are expected; an overlap that is not
in the known hierarchy excludes the match, which favours precision over recall.
    """
    if claimed_group in MARKER_GROUPS or claimed_group not in _ALL_GROUPS:
        return None
    patterns = _compiled_patterns()
    claimed_patt = patterns.get(claimed_group)
    if claimed_patt is None:
        return None
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return None
    claimed_atoms = [frozenset(m) for m in mol.GetSubstructMatches(claimed_patt, uniquify=True)]
    if not claimed_atoms:
        return None
    for other_name, other_patt in patterns.items():
        if other_name == claimed_group or other_name in MARKER_GROUPS:
            continue
        if (claimed_group, other_name) in KNOWN_HIERARCHY or (claimed_group, other_name) in DEFERRED_OVERLAPS:
            continue
        other_atoms = [frozenset(m) for m in mol.GetSubstructMatches(other_patt, uniquify=True)]
        if not other_atoms:
            continue
        if any(ca < oa for ca in claimed_atoms for oa in other_atoms):
            return other_name
    return None


_ACCFG_NAME_ALIAS: dict[str, str] = {"carboxyl": "carboxylic_acid"}


def _accfg_direct_name(name: str) -> str | None:
    g = _ALL_ALIAS_TO_GROUP.get(str(name).strip().lower(), name)
    m = _ALL_GROUPS.get(g)
    return accfg_groups.resolve_accfg_name(g, m["smarts"] if m else None)


def resolved_group_matches(smiles: str, name: str) -> list[tuple[int, ...]] | None:
    """Atom tuples for every real match of `name`, or None if the group has no exact judgement.

Counting and path measurement need to know how many instances there are and where they sit.
For groups that correspond one-to-one to the vendored functional-group algorithm, that
algorithm decides; for every other name this returns None so the caller falls back to plain
SMARTS matching.
    """
    name = _ACCFG_NAME_ALIAS.get(name, name)
    if name in _ACCFG_CANONICAL_GROUPS:
        return accfg_groups.group_match_atoms(smiles, name)
    direct = _accfg_direct_name(name)
    if direct is not None:
        return accfg_groups.direct_match_atoms(smiles, direct)
    return None


def path_group_atoms(smiles: str, name: str) -> list[tuple[int, ...]] | None:
    """As resolved_group_matches, but for shortest-path measurement.

Carboxylic acid and carboxylate return their full match (carbonyl carbon, double-bonded
oxygen and hydroxyl oxygen) rather than the single-atom anchor used for counting. Which atom
of a group forms the boundary is decided by whichever atom is actually closest, so narrowing
the group in advance would exclude the real nearest atom.
    """
    name = _ACCFG_NAME_ALIAS.get(name, name)
    if name in _ACCFG_CANONICAL_GROUPS:
        return accfg_groups.full_match_atoms(smiles, name)
    direct = _accfg_direct_name(name)
    if direct is not None:
        return accfg_groups.direct_match_atoms(smiles, direct)
    return None


_GROUP_LABEL: dict[str, str] = {
    "carboxyl": "carboxyl group", "ester": "ester group", "ether": "ether group",
    "sulfone": "sulfone group", "sulfonic_acid": "sulfonic acid group", "hydroxyl": "hydroxyl group",
    "alcohol": "alcohol group", "amine": "amine group", "amide": "amide group",
    "nitro": "nitro group", "ketone": "ketone group", "aldehyde": "aldehyde group",
    "aromatic_ring": "aromatic ring", "benzene_ring": "benzene ring", "halogen": "halogen",
    "fluorine": "fluorine", "chlorine": "chlorine", "bromine": "bromine", "iodine": "iodine",
    "sulfur": "sulfur", "fused_ring": "fused ring", "transition_metal": "transition metal",
    "deuterium": "deuterium",
    "nitrile": "nitrile group", "urea": "urea group", "carbamate": "carbamate group",
    "guanidine": "guanidine group", "thiourea": "thiourea group", "isocyanate": "isocyanate group",
    "isothiocyanate": "isothiocyanate group", "anhydride": "anhydride group", "lactone": "lactone group",
    "lactam": "lactam group", "imide": "imide group", "amidine": "amidine group",
    "thioamide": "thioamide group", "oxime": "oxime group", "hydrazone": "hydrazone group",
    "hydrazine": "hydrazine group", "hydroxylamine": "hydroxylamine group", "epoxide": "epoxide group",
    "acyl_halide": "acyl halide group", "sulfonamide": "sulfonamide group",
    "sulfinic_acid": "sulfinic acid group", "phosphonic_acid": "phosphonic acid group",
    "phosphoric_acid": "phosphoric acid group", "acetal": "acetal group", "phenol": "phenol group",
    "disulfide": "disulfide group", "azide": "azide group", "n_oxide": "N-oxide group",
}
_SMARTS_TO_LABEL: dict[str, str] = {
    _m["smarts"]: _GROUP_LABEL.get(_g, _g) for _g, _m in FUNCTIONAL_GROUPS.items()
}
_SMARTS_TO_LABEL = {
    **{_m["smarts"]: f"{_m['aliases'][0]} group" for _m in EXTENDED_FUNCTIONAL_GROUPS.values()},
    **_SMARTS_TO_LABEL,
}
_FEATURE_LABEL: dict[str, str] = {
    "chiral_centers": "chiral center", "chiral": "chiral center", "stereocenters": "chiral center",
    "defined_stereocenters": "chiral center", "키랄중심": "chiral center", "키랄 중심": "chiral center",
    "r_center": "R-configured center", "r_centers": "R-configured center", "r_configured": "R-configured center",
    "s_center": "S-configured center", "s_centers": "S-configured center", "s_configured": "S-configured center",
    "e_bond": "E (trans) double bond", "e_bonds": "E (trans) double bond",
    "z_bond": "Z (cis) double bond", "z_bonds": "Z (cis) double bond",
    "rings": "ring", "ring_count": "ring", "고리": "ring", "고리수": "ring",
    "aromatic_rings": "aromatic ring", "aromatic_ring_count": "aromatic ring", "방향족고리": "aromatic ring",
}


_Z_TO_SYM = {z: sym for sym, z in _ELEMENT_Z.items()}


def _bare_element_smarts(smarts: str) -> str | None:
    s = smarts.strip()
    if not (s.startswith("[") and s.endswith("]")):
        return None
    inner = s[1:-1]
    if inner.startswith("#"):
        try:
            return _Z_TO_SYM.get(int(inner[1:]))
        except ValueError:
            return None
    cap = inner[:1].upper() + inner[1:].lower() if inner else inner
    return cap if cap in _ELEMENT_SYMBOLS else None


def count_label(cf: dict) -> str:
    """Human-readable name for whatever a count filter counts, used in result columns and notes.

A known functional-group SMARTS gives the domain term, a single-element SMARTS gives
"<symbol> atoms", and anything else gives the SMARTS itself.
    """
    if cf.get("smarts"):
        sm = cf["smarts"]
        if sm in _SMARTS_TO_LABEL:
            return _SMARTS_TO_LABEL[sm]
        el = _bare_element_smarts(sm)
        return f"{el} atoms" if el else sm
    if cf.get("element"):
        return f"{str(cf['element']).strip().capitalize()} atoms"
    feat = str(cf.get("feature") or "").strip().lower()
    return _FEATURE_LABEL.get(feat, cf.get("feature") or "count")



_SMARTS_ONLY_CHARS = set("~,;!$%*")


def _looks_like_concrete_pattern(smarts: str) -> bool:
    if any(ch in _SMARTS_ONLY_CHARS for ch in smarts):
        return False
    return "[" not in smarts and "]" not in smarts


def validate_smarts(smarts: str) -> dict[str, Any]:
    """Check that a SMARTS parses, and for fully specified patterns that the structure can exist.

The SMARTS parser accepts a query, so it does not check valence or kekulisation -- correct,
since a wildcard or recursive pattern need not describe a real molecule. But a hand-written
named ring system passes that leniency too, even when the ring-closure digits are paired
wrongly. So a pattern containing no query syntax at all is parsed once more as SMILES and
sanitised; if that fails the pattern is reported invalid.
    """
    if not isinstance(smarts, str) or not smarts.strip():
        return {"smarts": smarts, "valid": False, "reason": "empty string or not a string"}
    patt = Chem.MolFromSmarts(smarts)
    if patt is None:
        return {"smarts": smarts, "valid": False, "reason": "RDKit parsing failed (SMARTS syntax error)"}
    if _looks_like_concrete_pattern(smarts):
        m = Chem.MolFromSmiles(smarts, sanitize=False)
        if m is not None:
            try:
                Chem.SanitizeMol(m)
            except Exception as e:
                return {"smarts": smarts, "valid": False,
                        "reason": f"Syntax is valid SMARTS, but the structure is not chemically realizable "
                                  f"({e}); check the ring/bond connectivity (e.g. a fused-ring SMARTS with a "
                                  f"misplaced ring-closure digit)."}
    return {"smarts": smarts, "valid": True,
            "num_atoms": patt.GetNumAtoms(), "num_bonds": patt.GetNumBonds()}


def _candidate_groups(key: str, limit: int = 5) -> list[str]:
    aliases = list(_ALL_ALIAS_TO_GROUP.keys())
    close = difflib.get_close_matches(key, aliases, n=limit * 2, cutoff=0.6)
    seen: list[str] = []
    for alias in close:
        g = _ALL_ALIAS_TO_GROUP[alias]
        if g not in seen:
            seen.append(g)
        if len(seen) >= limit:
            break
    return seen


ANCHOR_SMARTS: dict[str, str] = {
    "amide":     "[#7]~[#6]=[#8]",
    "amine":     "[#7]",
    "ester":     "[#8]~[#6]=[#8]",
    "hydroxyl":  "[#8;H1,H2]",
    "thioether": "[#16]",
}


def anchor_smarts(group: str, judgement: str) -> str:
    """SMARTS used to anchor the SQL search for this group, which may be broader than the pattern
used for the final judgement. Groups that need no widening return the judgement pattern.
    """
    return ANCHOR_SMARTS.get(group, judgement)


def has_exact_judgement(group: str) -> bool:
    """Whether this group can be judged by the vendored functional-group algorithm.

True for every group that corresponds one-to-one to that algorithm's catalogue. For those,
a broad anchor is safe: the algorithm starts from the same SMARTS and only narrows the
matches when it resolves overlaps, so the anchor is always a superset of the final answer.
    """
    if _ACCFG_NAME_ALIAS.get(group, group) in _ACCFG_CANONICAL_GROUPS:
        return True
    return _accfg_direct_name(group) is not None


_ISOTOPE_SPECIAL = {"deuterium": ("H", 2), "heavy hydrogen": ("H", 2), "d atom": ("H", 2),
                    "중수소": ("H", 2), "tritium": ("H", 3), "삼중수소": ("H", 3),
                    "protium": ("H", 1), "경수소": ("H", 1)}


@functools.lru_cache(maxsize=1)
def _element_name_to_symbol() -> dict[str, str]:
    out: dict[str, str] = {}
    for name, meta in ELEMENT_GROUPS.items():
        m = re.search(r"\(([A-Z][a-z]?)\)\s*$", str(meta.get("source") or ""))
        if m:
            out[name.strip().lower()] = m.group(1)
            for al in (meta.get("aliases") or []):
                out[str(al).strip().lower()] = m.group(1)
    return out


def parse_isotope_name(name: str) -> tuple[str, int] | None:
    """Parse an isotope name into (element symbol, mass number).

Accepts forms such as 'carbon-13', 'C-13', '13C' and 'deuterium'. This only interprets the
name; whether the element exists and the mass number is plausible is decided by
isotope_smarts().
    """
    key = re.sub(r"[\s_]+", " ", str(name).strip().lower())
    if key in _ISOTOPE_SPECIAL:
        return _ISOTOPE_SPECIAL[key]
    names = _element_name_to_symbol()
    m = re.fullmatch(r"(\d{1,3})\s*-?\s*([a-z]{1,2})", key)          # 13c, 2 h
    if m and m.group(2).capitalize() in _ELEMENT_SYMBOLS:
        return m.group(2).capitalize(), int(m.group(1))
    m = re.fullmatch(r"([a-z]{1,2})\s*-\s*(\d{1,3})", key)
    if m and m.group(1).capitalize() in _ELEMENT_SYMBOLS:
        return m.group(1).capitalize(), int(m.group(2))
    m = re.fullmatch(r"(.+?)\s*-?\s*(\d{1,3})", key)
    if m:
        sym = names.get(m.group(1).strip())
        if sym:
            return sym, int(m.group(2))
    return None


def resolve_group(name: str) -> dict[str, Any]:
    """Resolve a functional-group name to its SMARTS, anchor SMARTS and judgement capability.

Both the core table (which the prompt lists) and the extended table (which it does not) are
searched, and the core table wins a name collision. Returns status=unknown for a name
neither table holds.

Searching and judging are split: SQL narrows candidates with the broad anchor, and the
decision is made afterwards in Python, on one path whatever the size of the database.
    """
    key = str(name).strip().lower()
    if key in _ALL_ALIAS_TO_GROUP:
        g = _ALL_ALIAS_TO_GROUP[key]
        m = _ALL_GROUPS[g]
        out = {"status": "ok", "group": g, "smarts": m["smarts"],
               "dense_col": m.get("dense_col"), "note": m.get("note"),
               "exact_judgement": has_exact_judgement(g),
               "anchor_smarts": anchor_smarts(g, m["smarts"])}
        return out
    iso = parse_isotope_name(key)
    if iso is not None:
        g = isotope_smarts(iso[0], iso[1])
        if g.get("status") == "ok":
            return {"status": "ok", "group": f"{iso[0]}-{iso[1]}", "smarts": g["smarts"],
                    "dense_col": None, "exact_judgement": False, "anchor_smarts": g["smarts"],
                    "note": f"Isotope label {iso[0]}-{iso[1]} (resolved from the name; "
                            f"the isotope field takes the same condition as "
                            f'{{"element": "{iso[0]}", "mass": {iso[1]}}}).'}
    candidates = _candidate_groups(key)
    hint = "Provide a SMARTS directly or build one with build_substructure_query."
    if candidates:
        hint = (f"No exact match. Did you mean one of: {', '.join(candidates)}? "
                "If none of these is right, " + hint)
    return {"status": "unknown", "input": name, "candidates": candidates, "hint": hint}


def isotope_smarts(element: Any = None, mass: Any = None) -> dict[str, Any]:
    """Build and validate a SMARTS for an isotope-labelled atom.

For example (C, 13) gives '[13C]' and (H, 2) gives '[2H]'. The element is case-insensitive
and normalised, which prevents an aromatic lowercase symbol being used by accident.

Both arguments are optional, and an omitted one reads as "any". There are close to three
thousand nuclides, so the set cannot be closed by listing it, and requests of the form
"exclude anything isotope-labelled" are real. An unspecified isotope is 0 in SMARTS, so
`!0` covers all of them:
    (C, 13)    -> '[13C]'     that one nuclide
    (C, None)  -> '[#6;!0*]'  any isotope of carbon
The semicolon fixes the precedence; without it the pattern does not parse as intended.
    """
    has_el = isinstance(element, str) and element.strip()
    has_m = mass is not None and str(mass).strip() != ""
    if not has_el and not has_m:
        return {"status": "ok", "smarts": "[!0*]", "element": None, "mass": None,
                "note": "Any atom carrying an isotope label (any element, any mass number)."}
    sym = None
    if has_el:
        sym = element.strip()
        sym = sym[0].upper() + sym[1:].lower()
        if sym not in _ELEMENT_SYMBOLS:
            return {"status": "error", "input": element,
                    "reason": f"Unknown element symbol: {element}"}
    m = None
    if has_m:
        try:
            m = int(mass)
        except (TypeError, ValueError):
            return {"status": "error", "reason": f"mass (mass number) must be an integer: {mass!r}"}
        if not (1 <= m <= 300):
            return {"status": "error", "reason": f"mass (mass number) is out of range (1-300): {m}"}
    if sym is not None and m is not None:
        smarts = f"[{m}{sym}]"
    elif sym is not None:
        z = Chem.GetPeriodicTable().GetAtomicNumber(sym)
        smarts = f"[#{z};!0*]"
    else:
        smarts = f"[{m}*]"
    v = validate_smarts(smarts)
    if not v["valid"]:
        return {"status": "error", "smarts": smarts, "reason": v.get("reason")}
    note = None
    if sym == "H" and m == 2:
        note = "Deuterium (²H)."
    elif sym == "H" and m == 3:
        note = "Tritium (³H)."
    elif m is None:
        note = f"Any isotope label on {sym} (any mass number)."
    elif sym is None:
        note = f"Any element with mass number {m}."
    return {"status": "ok", "smarts": smarts, "element": sym, "mass": m, "note": note}



def linker_smarts(group_a: str, group_b: str, n_atoms_between: int,
                  atom: str = "*") -> dict[str, Any]:
    """Build a SMARTS for functional group A separated from group B by n atoms.

Two choices matter. The atoms in between default to any atom, not to carbon. And every bond
in the linker, including the two at the group boundaries, is the any-bond operator '~', so
single, double, triple and aromatic connections all match; the default bond would match only
single and aromatic ones and would miss a connection through a double bond.

    linker_smarts('sulfone', 'carboxyl', 4)
        -> S(=O)(=O)~[*]~[*]~[*]~[*]~C(=O)O
    """
    ra, rb = resolve_group(group_a), resolve_group(group_b)
    sa = ra["smarts"] if ra["status"] == "ok" else group_a
    sb = rb["smarts"] if rb["status"] == "ok" else group_b
    if n_atoms_between < 0:
        return {"status": "error", "reason": "n_atoms_between must be 0 or greater."}
    _toks = [t.strip() for t in str(atom).split(",") if t.strip()]
    _bad = [t for t in _toks
            if not (t in ("*", "a", "A") or t.startswith("#")
                    or (t[0].upper() + t[1:].lower()) in _ELEMENT_SYMBOLS)]
    if _bad:
        return {"status": "error",
                "reason": f"unknown element symbol(s) in atom: {', '.join(_bad)} "
                          f"(use an atomic number like \"#6\", or a real element symbol)"}
    link = "".join(f"~[{atom}]" for _ in range(n_atoms_between))
    smarts = f"{sa}{link}~{sb}"
    v = validate_smarts(smarts)
    warns = []
    if str(atom).strip() in ("*", "", "[*]"):
        warns.append(
            f"[unrestricted linker] The {n_atoms_between} atom(s) between the two groups are NOT "
            f"restricted to any element - this SMARTS matches a path through N, O, S, anything. "
            f"If the request restricts what those atoms may be, pass atom=\"#6\" (atomic number; "
            f"comma-separate for several, e.g. \"#6,#8\"), or use path_filters with "
            f"elements=[...]. Do NOT describe the path as restricted unless you actually "
            f"restricted it.")
    return {"status": "ok" if v["valid"] else "error", "smarts": smarts,
            "n_atoms_between": n_atoms_between, "atom": atom, "warnings": warns,
            "note": "The atoms between are arbitrary atoms ([*]), and every bond of the linker (including both "
                    "functional-group boundaries) is an arbitrary bond (~) (so connections through double/aromatic "
                    "bonds also match). This SMARTS matches 'exactly n' only (not 'at least/at most'). If you need "
                    "at least/at most/range or a path element restriction, use path_filters of search_molecules instead of this SMARTS.",
            "valid": v["valid"], "reason": v.get("reason")}


def elements_only(allowed: list[str]) -> dict[str, Any]:
    """Build a "forbidden atom" SMARTS for a whitelist of elements.

A molecule matching the returned pattern contains an element that is not allowed, so the
search uses it negated.

    elements_only(['C', 'H', 'O']) -> {"forbidden_smarts": "[!#6;!#1;!#8]"}
    """
    pt = Chem.GetPeriodicTable()
    zs = []
    unknown = []
    for e in allowed:
        sym = str(e).strip()
        sym = sym[0].upper() + sym[1:].lower() if sym else sym
        z = _ELEMENT_Z.get(sym) or (pt.GetAtomicNumber(sym) if sym in _ELEMENT_SYMBOLS else None)
        (zs.append(z) if z else unknown.append(e))
    if unknown:
        return {"status": "error", "reason": f"Unknown elements: {unknown}"}
    cond = ";".join(f"!#{z}" for z in zs)
    forbidden = f"[{cond}]"
    if 1 not in zs:
        forbidden = f"[$({forbidden}),$([!H0])]"
    v = validate_smarts(forbidden)
    return {"status": "ok" if v["valid"] else "error",
            "forbidden_smarts": forbidden, "allowed": allowed,
            "usage": "Use as NOT (mol @> forbidden_smarts) -> molecule composed only of allowed elements",
            "valid": v["valid"]}


def ring_at_least(n: int, max_size: int = 12) -> dict[str, Any]:
    """SMARTS matching a molecule that has a ring of size n or larger."""
    if n < 3:
        n = 3
    sizes = list(range(n, max_size + 1))
    smarts = "[" + ",".join(f"r{s}" for s in sizes) + "]"
    v = validate_smarts(smarts)
    return {"status": "ok" if v["valid"] else "error", "smarts": smarts,
            "min_ring_size": n, "max_ring_size": max_size,
            "note": f"A molecule with an atom belonging to a ring of size {n}-{max_size}.", "valid": v["valid"]}



def verify_smarts(smarts: str,
                  positive_examples: list[str] | None = None,
                  negative_examples: list[str] | None = None) -> dict[str, Any]:
    """Check that a SMARTS is valid and that it matches what was intended.

positive_examples are SMILES that should match and negative_examples are SMILES that should
not. The result reports each example separately as well as the overall verdict.
    """
    v = validate_smarts(smarts)
    if not v["valid"]:
        return {"status": "invalid_smarts", "smarts": smarts, "valid": False,
                "reason": v["reason"]}
    patt = Chem.MolFromSmarts(smarts)

    def _match(smi):
        m = Chem.MolFromSmiles(smi)
        if m is None:
            return {"smiles": smi, "parse_error": True}
        ms = m.GetSubstructMatches(patt)
        return {"smiles": smi, "matched": len(ms) > 0, "num_matches": len(ms)}

    pos = [_match(s) for s in (positive_examples or [])]
    neg = [_match(s) for s in (negative_examples or [])]
    pos_ok = all(r.get("matched") for r in pos) if pos else None
    neg_ok = all(r.get("matched") is False for r in neg) if neg else None
    intent_ok = None
    if pos_ok is not None or neg_ok is not None:
        intent_ok = (pos_ok in (True, None)) and (neg_ok in (True, None))
    return {"status": "ok", "smarts": smarts, "valid": True,
            "num_atoms": v["num_atoms"], "num_bonds": v["num_bonds"],
            "positive": pos, "negative": neg,
            "positive_all_match": pos_ok, "negative_all_reject": neg_ok,
            "intent_ok": intent_ok}


def count_matches(smiles: str, smarts: str) -> dict[str, Any]:
    """How many times a pattern matches within one molecule."""
    patt = Chem.MolFromSmarts(smarts)
    mol = Chem.MolFromSmiles(smiles)
    if patt is None:
        return {"error": "invalid smarts"}
    if mol is None:
        return {"error": "invalid smiles"}
    return {"smiles": smiles, "smarts": smarts,
            "num_matches": len(mol.GetSubstructMatches(patt))}


FEATURE_SYNONYMS: dict[str, tuple[str, ...]] = {
    "chiral_centers": ("chiral_centers", "chiral", "stereocenters", "defined_stereocenters",
                       "키랄중심", "키랄 중심"),
    "r_center":       ("r_center", "r_centers", "r_configured", "r-center"),
    "s_center":       ("s_center", "s_centers", "s_configured", "s-center"),
    "e_bond":         ("e_bond", "e_bonds", "e_double_bond", "trans_bond"),
    "z_bond":         ("z_bond", "z_bonds", "z_double_bond", "cis_bond"),
    "rings":          ("rings", "ring_count", "고리", "고리수"),
    "aromatic_rings": ("aromatic_rings", "aromatic_ring_count", "방향족고리"),
}
KNOWN_FEATURES: frozenset[str] = frozenset(x for v in FEATURE_SYNONYMS.values() for x in v)


def known_feature(name) -> bool:
    """Whether count_of can actually count this feature name."""
    return str(name or "").strip().lower() in KNOWN_FEATURES



def count_of(smiles: str, cf: dict) -> int | None:
    """Count whatever a count filter asks for in one molecule, or None if it cannot be counted.

    smarts   how many times the SMARTS matches, e.g. [OX2H] counts hydroxyls
    element  how many atoms of that element, with explicit hydrogens added for 'H'
    feature  one of: chiral_centers / defined_stereocenters (centres with an assigned R or S,
             unassigned ones excluded), r_center / s_center, e_bond / z_bond, rings,
             aromatic_rings

When the filter names a known group as well as a SMARTS, the group's real judgement is used
instead of the raw pattern.
    """
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return None
    if cf.get("smarts"):
        if cf.get("group"):
            resolved = resolved_group_matches(smiles, cf["group"])
            if resolved is not None:
                return len(resolved)
        patt = Chem.MolFromSmarts(cf["smarts"])
        if patt is None:
            return None
        return len(mol.GetSubstructMatches(patt))
    if cf.get("element"):
        sym = str(cf["element"]).strip().capitalize()
        if sym == "H":
            mol = Chem.AddHs(mol)
        return sum(1 for a in mol.GetAtoms() if a.GetSymbol() == sym)
    feat = str(cf.get("feature") or "").strip().lower()
    if feat in FEATURE_SYNONYMS["chiral_centers"]:
        centers = Chem.FindMolChiralCenters(mol, includeUnassigned=False,
                                            useLegacyImplementation=False)
        return len(centers)
    if feat in FEATURE_SYNONYMS["r_center"]:
        centers = Chem.FindMolChiralCenters(mol, includeUnassigned=False,
                                            useLegacyImplementation=False)
        return sum(1 for _, code in centers if code == "R")
    if feat in FEATURE_SYNONYMS["s_center"]:
        centers = Chem.FindMolChiralCenters(mol, includeUnassigned=False,
                                            useLegacyImplementation=False)
        return sum(1 for _, code in centers if code == "S")
    if feat in FEATURE_SYNONYMS["e_bond"]:
        return sum(1 for b in mol.GetBonds() if b.GetStereo() == Chem.BondStereo.STEREOE)
    if feat in FEATURE_SYNONYMS["z_bond"]:
        return sum(1 for b in mol.GetBonds() if b.GetStereo() == Chem.BondStereo.STEREOZ)
    if feat in FEATURE_SYNONYMS["rings"]:
        return mol.GetRingInfo().NumRings()
    if feat in FEATURE_SYNONYMS["aromatic_rings"]:
        ri = mol.GetRingInfo()
        return sum(1 for ring in ri.AtomRings()
                   if all(mol.GetAtomWithIdx(i).GetIsAromatic() for i in ring))
    return None


def allowed_atomic_nums(elements) -> set[int] | None:
    """Turn element symbols into atomic numbers, or None if any symbol is unknown."""
    if not elements:
        return None
    nums: set[int] = set()
    pt = Chem.GetPeriodicTable()
    for e in elements:
        sym = str(e).strip()
        sym = sym[0].upper() + sym[1:].lower() if sym else sym
        if sym not in _ELEMENT_SYMBOLS:
            return None
        nums.add(_ELEMENT_Z.get(sym) or pt.GetAtomicNumber(sym))
    return nums


H_PRESENCE_SMARTS = "[!H0,#1]"


def element_smarts(symbol: str) -> str | None:
    """SMARTS asking whether one element is present, or None for an unknown symbol.

This is the only place where an element is translated into a SMARTS; structure filters and
count-filter anchors both come through here.
    """
    z = allowed_atomic_nums([symbol])
    if not z:
        return None
    zz = next(iter(z))
    return H_PRESENCE_SMARTS if zz == 1 else f"[#{zz}]"


def group_shortest_path(smiles: str, smarts_a: str, smarts_b: str,
                        elements=None, group_a: str | None = None,
                        group_b: str | None = None) -> dict[str, Any] | None:
    """Number of atoms lying between functional groups A and B along the shortest path.

When group names are given, the real functional-group judgement supplies the atoms; an
unknown name falls back to matching the raw SMARTS, which is what happens when the model
writes a pattern itself.

One atom is chosen from each group so that the two are the closest such pair, and the atoms
between them -- the shortest path minus its two endpoints -- are counted. Which atom of a
multi-atom group forms the boundary is therefore not fixed in advance: the molecule decides.
    """
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return None
    raw_a = path_group_atoms(smiles, group_a) if group_a else None
    if raw_a is None:
        pa = Chem.MolFromSmarts(smarts_a)
        if pa is None:
            return None
        raw_a = [tuple(m) for m in mol.GetSubstructMatches(pa)]
    raw_b = path_group_atoms(smiles, group_b) if group_b else None
    if raw_b is None:
        pb = Chem.MolFromSmarts(smarts_b)
        if pb is None:
            return None
        raw_b = [tuple(m) for m in mol.GetSubstructMatches(pb)]
    a_matches = [set(m) for m in raw_a]
    b_matches = [set(m) for m in raw_b]
    if not a_matches or not b_matches:
        return None
    allowed = None
    if elements:
        allowed = allowed_atomic_nums(elements)
        if allowed is None:
            return None
    best = None                              # (n_intermediate, elements_ok)
    for ta in a_matches:
        for tb in b_matches:
            if ta & tb:
                continue
            for a in ta:
                for b in tb:
                    path = Chem.GetShortestPath(mol, a, b)
                    if not path:
                        continue
                    inter = path[1:-1]
                    ok = True if allowed is None else all(
                        mol.GetAtomWithIdx(x).GetAtomicNum() in allowed for x in inter)
                    cand = (len(inter), ok)
                    if best is None or cand[0] < best[0] or (cand[0] == best[0] and cand[1] and not best[1]):
                        best = cand
    if best is None:
        return None
    return {"n": best[0], "elements_ok": best[1]}



def chain_class(saturated: bool = True, cyclic: bool = False,
                branched: bool = False) -> dict[str, Any]:
    """Build verified structure filters for a hydrocarbon chain class.

The awkward part of these patterns is a bundle of negative conditions, so the harness owns
them and the model copies the result straight into a search. The defaults
(saturated, acyclic, unbranched) describe a straight-chain alkane.

Every filter returned is a negative or composition condition, none of which can use an
index, so the result carries a warning to combine it with an indexable condition such as a
property range.
    """
    filters: list[dict] = [{"elements_only": ["C", "H"]}]
    desc = ["composed only of C and H"]
    if saturated:
        filters.append({"smarts": "*=*", "present": False})
        filters.append({"smarts": "*#*", "present": False})
        desc.append("saturated (no double/triple bonds)")
    if not cyclic:
        filters.append({"smarts": "[R]", "present": False})
        desc.append("acyclic (chain-form)")
    if not branched:
        filters.append({"smarts": "[#6]([#6])([#6])[#6]", "present": False})
        desc.append("unbranched (straight-chain)")
    return {"status": "ok", "structure_filters": filters,
            "description": " / ".join(desc),
            "warning": "These are all negative/element-composition conditions, so they cannot use an index. "
                       "Use together with index conditions such as properties to narrow candidates (running alone may be slow).",
            "note": "Put these structure_filters directly into the structure_filters of search_molecules."}


_CHAIN_ATOM = "[CX4;H2,H3;!R]"


def _chain(n: int) -> str:
    return "-".join([_CHAIN_ATOM] * max(1, int(n)))


COMPOUND_CLASSES: dict[str, dict[str, Any]] = {
    "long_chain": {
        "name": "long-chain (aliphatic chain of n or more carbons)",
        "smarts": lambda n: _chain(n),
        "and_filters": [],
        "aliases": ["long chain", "long-chain", "longchain", "장쇄", "긴 사슬", "long chain compound",
                    "aliphatic chain"],
        "signature": [_CHAIN_ATOM], "groups": [],
        "description": "an unbranched, non-ring run of {n} or more sp3 carbons",
    },
    "paraffin": {
        "name": "paraffin (long-chain saturated hydrocarbon)",
        "smarts": lambda n: _chain(n),
        "and_filters": [{"elements_only": ["C", "H"]},
                        {"smarts": "*=*", "present": False},
                        {"smarts": "*#*", "present": False}],
        "aliases": ["paraffin", "paraffins", "paraffin wax", "n-alkane", "n-alkanes", "normal alkane",
                    "파라핀", "노말알칸", "노르말알칸", "직쇄알칸", "직쇄 알칸", "파라핀왁스"],
        "signature": [_CHAIN_ATOM], "groups": [], "elements_only": ["C", "H"],
        "description": "a run of {n} or more chain carbons, and (when used alone) the whole molecule "
                       "restricted to C/H with no double or triple bonds",
    },
    "fatty_alcohol": {
        "name": "fatty alcohol (long-chain primary alcohol)",
        "smarts": lambda n: _chain(max(1, n - 1)) + "-[CX4H2;!R]-[OX2H]",
        "and_filters": [],
        "aliases": ["fatty alcohol", "fatty alcohols", "long-chain alcohol", "지방알코올",
                    "지방 알코올", "고급알코올", "고급 알코올"],
        "signature": ["[CX4H2;!R]-[OX2H]"], "groups": ["hydroxyl", "alcohol"],
        "description": "a primary -CH2-OH at the end of a chain of {n} or more carbons",
    },
    "fatty_acid": {
        "name": "fatty acid (long-chain carboxylic acid)",
        "smarts": lambda n: _chain(max(1, n - 1)) + "-C(=O)-[OX2H1]",
        "and_filters": [],
        "aliases": ["fatty acid", "fatty acids", "long-chain carboxylic acid", "지방산", "지방 산"],
        "signature": ["C(=O)-[OX2H1]"], "groups": ["carboxyl"],
        "description": "a -COOH at the end of a chain of {n} or more carbons (the acid carbon counts)",
    },
    "fatty_acid_ester": {
        "name": "fatty acid ester (ester of a long-chain acid)",
        "smarts": lambda n: _chain(max(1, n - 1)) + "-C(=O)-[OX2]-[#6]",
        "and_filters": [],
        "aliases": ["fatty acid ester", "fatty acid esters", "fatty ester", "fatty esters",
                    "long-chain ester", "지방산 에스터", "지방산 에스테르", "지방산에스터",
                    "지방산에스테르", "지방 에스터"],
        "signature": ["C(=O)-[OX2]-[#6]"], "groups": ["ester"],
        "description": "an ester carbonyl at the end of a chain of {n} or more carbons "
                       "(the acyl side is the fatty part)",
    },
    "wax_ester": {
        "name": "wax ester (long chain on both sides of the ester)",
        "smarts": lambda n: (_chain(max(1, n - 1)) + "-C(=O)-[OX2]-" + _chain(n)),
        "and_filters": [],
        "aliases": ["wax ester", "wax esters", "왁스 에스터", "왁스에스터", "왁스 에스테르"],
        "signature": ["C(=O)-[OX2]-[CX4;H2,H3;!R]"], "groups": ["ester"],
        "description": "an ester with a chain of {n} or more carbons on BOTH the acyl and alkoxy sides",
    },
    "fatty_amine": {
        "name": "fatty amine (long-chain primary/secondary amine)",
        "smarts": lambda n: _chain(max(1, n - 1)) + "-[CX4H2;!R]-[NX3;H1,H2;!$(N-C=O)]",
        "and_filters": [],
        "aliases": ["fatty amine", "fatty amines", "long-chain amine", "지방아민", "지방 아민"],
        "signature": ["[NX3;H1,H2;!$(N-C=O)]"], "groups": ["amine"],
        "description": "an -CH2-NH2/-CH2-NH- at the end of a chain of {n} or more carbons",
    },
    "fatty_amide": {
        "name": "fatty amide (amide of a long-chain acid)",
        "smarts": lambda n: _chain(max(1, n - 1)) + "-C(=O)-[NX3]",
        "and_filters": [],
        "aliases": ["fatty amide", "fatty amides", "long-chain amide", "지방아마이드", "지방 아마이드",
                    "지방아미드"],
        "signature": ["C(=O)-[NX3]"], "groups": ["amide"],
        "description": "an amide carbonyl at the end of a chain of {n} or more carbons",
    },
}

_CLASS_ALIAS: dict[str, str] = {}
for _ck, _cm in COMPOUND_CLASSES.items():
    _CLASS_ALIAS[_ck] = _ck
    _CLASS_ALIAS[_ck.replace("_", " ")] = _ck
    for _ca in _cm["aliases"]:
        _CLASS_ALIAS[_ca.lower()] = _ck

DEFAULT_MIN_CHAIN = 8


def resolve_compound_class(name: str) -> str | None:
    """Resolve a compound-class name or alias to its canonical key, or None."""
    if not name:
        return None
    return _CLASS_ALIAS.get(str(name).strip().lower().replace("-", " ").replace("_", " ")) \
        or _CLASS_ALIAS.get(str(name).strip().lower())


def compound_class(names, min_chain: int = DEFAULT_MIN_CHAIN) -> dict[str, Any]:
    """Build verified structure filters for one or more compound classes.

A single class is expressed exactly, including any whole-molecule conditions it needs.
Several classes read as "any of these" and are emitted as a flat OR sharing one tag; a flat
OR cannot carry per-branch AND conditions, so whatever could not be attached is reported in
the result rather than dropped silently.
    """
    if isinstance(names, str):
        names = [names]
    names = [n for n in (names or []) if str(n).strip()]
    if not names:
        return {"status": "error",
                "reason": "compound_class requires at least one class name.",
                "known_classes": sorted(COMPOUND_CLASSES)}
    n = max(2, int(min_chain or DEFAULT_MIN_CHAIN))
    keys, unknown = [], []
    for nm in names:
        k = resolve_compound_class(nm)
        (keys.append(k) if k and k not in keys else (None if k else unknown.append(nm)))
    if unknown:
        import difflib
        close = difflib.get_close_matches(str(unknown[0]).lower(), list(_CLASS_ALIAS), n=3, cutoff=0.6)
        return {"status": "error",
                "reason": f"unknown compound class(es): {unknown}",
                "did_you_mean": close,
                "known_classes": sorted(COMPOUND_CLASSES)}

    single = len(keys) == 1
    filters: list[dict] = []
    dropped: list[str] = []
    descs: list[str] = []
    for k in keys:
        m = COMPOUND_CLASSES[k]
        sm = m["smarts"](n)
        v = validate_smarts(sm)
        if not v["valid"]:
            return {"status": "error", "reason": f"internal: invalid SMARTS for {k}: {sm}"}
        item = {"smarts": sm}
        if not single:
            item["or_tag"] = "cls"
        filters.append(item)
        descs.append(f"{m['name']}: " + m["description"].replace("{n}", str(n)))
        if m["and_filters"]:
            if single:
                filters.extend([dict(f) for f in m["and_filters"]])
            else:
                dropped.append(k)

    out: dict[str, Any] = {
        "status": "ok", "classes": keys, "min_chain": n,
        "structure_filters": filters,
        "description": " | ".join(descs),
        "note": ("Put these structure_filters into search_molecules as-is (they are already validated). "
                 f"The chain length is a LOWER bound, so a longer chain still matches min_chain={n} "
                 f"(a C30 n-alkane matches min_chain={n})."),
    }
    if not single:
        out["note"] += (" The classes are OR-ed together (same or_tag), so a molecule matching any one "
                        "of them qualifies.")
    if dropped:
        out["warning"] = (
            "Whole-molecule conditions could not be attached for " + ", ".join(dropped) + " because an "
            "OR bucket is flat (it cannot hold AND-groups). For "
            + ", ".join(dropped) +
            " that means the hydrocarbon-only / no-unsaturation restriction is NOT applied, so the "
            "bucket also admits molecules that carry a long chain plus a heteroatom group. For a union "
            "query this is usually harmless (such a molecule is typically a member of one of the other "
            "requested classes anyway). If you need it exact, run one call per class instead.")
    return out


_CLASS_MENTION_MIN = 3
_CLASS_MENTION_MIN_CJK = 2


def _alias_spans(text: str, catalog: dict) -> set[str]:
    low = str(text).lower()
    found: list[tuple[int, int, str]] = []
    for key, meta in catalog.items():
        needles = [key, key.replace("_", " ")] + list(meta.get("aliases") or [])
        for n in dict.fromkeys(needles):
            if not n or len(n) < (_CLASS_MENTION_MIN if n.isascii() else _CLASS_MENTION_MIN_CJK):
                continue
            if n.isascii():
                pat = r"(?<![a-z0-9])" + re.escape(n) + r"(?![a-z0-9])"
                found += [(m.start(), m.end(), key) for m in re.finditer(pat, low)]
            else:
                start = low.find(n)
                while start >= 0:
                    found.append((start, start + len(n), key))
                    start = low.find(n, start + 1)
    hits: set[str] = set()
    taken: list[tuple[int, int]] = []
    for st, en, key in sorted(found, key=lambda t: (-(t[1] - t[0]), t[0])):
        if any(st < b and a < en for a, b in taken):
            continue
        taken.append((st, en))
        hits.add(key)
    return hits


def mentioned_compound_classes(text: str) -> set[str]:
    """Compound-class keys that appear to be mentioned in a sentence."""
    if not text:
        return set()
    return _alias_spans(text, COMPOUND_CLASSES)


def mentioned_groups(text: str) -> set[str]:
    """Functional-group names that appear to be mentioned in a sentence.

A group name occurring inside a compound-class name does not count: "fatty alcohol" is one
mention of a class, not a request for an alcohol group, and the class side already covers
it. Class aliases are longer than group aliases, so the overlap check separates them.
    """
    if not text:
        return set()
    merged = {**{k: {"aliases": v.get("aliases") or []} for k, v in FUNCTIONAL_GROUPS.items()},
              **{f"__cls__{k}": {"aliases": v["aliases"]} for k, v in COMPOUND_CLASSES.items()}}
    return {k for k in _alias_spans(text, merged) if not k.startswith("__cls__")}


def class_is_covered(key: str, conditions: list[dict]) -> bool:
    """Whether a compound class is reflected, in any form, in a list of conditions.

Three forms count: the SMARTS that compound_class emits, a group name that stands for the
class, or elements_only=[C, H] for paraffins. The SMARTS text varies with the minimum chain
length, so the test is a substring match.
    """
    meta = COMPOUND_CLASSES.get(key)
    if not meta:
        return False
    sigs = meta.get("signature") or []
    groups = {g.lower() for g in (meta.get("groups") or [])}
    eo = {e.upper() for e in (meta.get("elements_only") or [])}
    for c in conditions:
        if not isinstance(c, dict):
            continue
        for field in ("smarts", "smarts_a", "smarts_b"):
            sm = c.get(field)
            if isinstance(sm, str) and any(sig in sm for sig in sigs):
                return True
        for field in ("group", "group_a", "group_b"):
            g = c.get(field)
            if isinstance(g, str) and g:
                rg = resolve_group(g)
                if rg.get("status") == "ok" and str(rg.get("group", "")).lower() in groups:
                    return True
        if eo and c.get("elements_only"):
            if {str(e).upper() for e in c["elements_only"]} == eo:
                return True
    return False
