"""Functional-group judgement by the actual AccFG algorithm.

AccFG (https://github.com/xuanliugit/AccFG, MIT) is vendored here. A single static SMARTS cannot
express its whole-molecule judgement, so rather than approximating it this module runs the
vendored copy (accfg_vendor/) and judges with it directly.

The module offers only pure functions that take one molecule and judge it -- it knows nothing about
a database or its size. On a large database, where judging every row is impractical, SQL first
narrows the candidates with `structure.ANCHOR_SMARTS` (a superset that is true by definition), and
only those candidates are run through here. There is one path regardless of database size.

ACCFG_GROUP_MAP is no more than a mapping that gathers the atom-group names listed in AccFG's own
published classification (`accfg_vendor/fgs_common.csv`, a copy this repository vendors
independently) into this project's group names. Whether a molecule matches is decided entirely by
the AccFG algorithm itself, so how this map is drawn is a matter of naming, not of judgement.
"""

from __future__ import annotations

import functools
import os
import sys

from rdkit import Chem


def mol(smiles: str):
    if not smiles:
        return None
    return Chem.MolFromSmiles(smiles)


ACCFG_GROUP_MAP: dict[str, set[str]] = {
    "ketone": {"ketone"},
    "aldehyde": {"aldehyde"},
    "ester": {
        "carboxylic ester", "lactone", "enolester",
        "carbonic acid diester", "carbonic acid monoester", "carbonic acid esterhalide",
        "1-oxaspiro[4.4]nonan-2-one",
    },
    "amide": {
        "amide", "primary amide", "secondary amide", "tertiary amide", "lactam", "azetidin-2-one",
        "imide", "N hetero imide", "imide acidic", "succinimide", "2,4-thiazolidinedione",
        "3a,7a-dihydro-1,2-benzothiazol-3-one", "Barbiturate",
        "2,9-diazaspiro[5.5]undecan-1-one", "1,3-Diazaspiro[4.4]non-1-en-4-one",
        "1,3,8-triazaspiro[4.5]decan-4-one", "8-azaspiro[4.5]decane-7,9-dione",
    },
    "urea": {"urea", "hydantoin", "Barbiturate"},
    "thiol": {"thiol", "Aryl thiol", "alkyl thiol"},
    "hydroxyl": {
        "hydroxy", "phenol", "primary hydroxyl", "secondary hydroxyl", "tertiary hydroxyl",
        "enol", "1,2-diol", "1,1-diol", "hemiacetal", "hemiaminal",
    },
    "amine": {
        "amine", "primary aliphatic amine", "secondary aliphatic amine", "tertiary aliphatic amine",
        "primary aromatic amine", "secondary aromatic amine", "tertiary aromatic amine",
        "secondary mixed amine", "tertiary mixed amine",
        "aziridine", "azetidine", "1,3-diazetidine", "pyrrolidine", "3-pyrroline", "2-pyrroline",
        "pyrazolidine", "imidazolidine", "2-pyrazoline", "2-imidazoline", "piperidine", "piperazine",
        "morpholine", "oxazin", "1,2-thiazine", "Thiomorpholine 1,1-dioxide", "thiomorpholine",
        "4H-1,4-thiazine", "2H-1,2-thiazine", "pyrrolizidine", "indoline", "decahydroisoquinoline",
        "4H-1,4-oxazine", "decahydroquinoline", "1,2-dihydroquinoline", "tetrahydroquinoline",
        "1,2-dihydroisoquinoline", "4H-quinolizine", "benzoxazine", "phenoxazine", "phenothiazine",
        "quinuclidine", "dihydroazepine", "azocane", "1-azaadamantane", "2-azaadamantane",
        "2,5-dihydroazepine", "azepine", "1,2-diazepine", "1H-1,4-diazepine", "azonane",
        "2-oxa-7-azaspiro[3.5]nonane", "1,4-dioxa-7-azaspiro[4.4]nonane",
        "1,4-dithia-7-azaspiro[4.4]nonane", "1,3a,4,6a-tetrahydropyrrolo[3,2-b]pyrrole",
    },
    "nitro": {"nitro"},
    "ether": {
        "ether", "dialkyl ether", "alkyl aryl ether", "diaryl ether", "enolether",
        "oxirane", "oxetane", "2H-oxete", "1,3-oxathiolane", "tetrahydrofuran", "1,3-dioxolane",
        "tetrahydropyran", "2H-pyran", "4H-pyran", "1,4-dioxane", "1,4-dioxine", "morpholine",
        "4H-1,3-oxazine", "2H-1,3-oxazine", "5-aza-oxine", "4H-1,4-oxazine", "2H-1,4-oxazine",
        "1,3-benzoxazine", "2H-chromene", "1H-isochromene", "3H-isochromene", "2H-1,4-benzoxazine",
        "phenoxazine", "phenoxathiine", "oxepane", "1-oxaspiro[4.5]decane",
        "2-oxa-7-azaspiro[3.5]nonane", "1,4-dioxa-7-azaspiro[4.4]nonane",
        "spiro[1H-2-benzofuran-3,2'-oxane]", "1,7-dioxaspiro[3.4]octane",
    },
    "nitrile": {"nitrile"},
    "thioether": {
        "thioether", "dialkyl thioether", "alkyl aryl thioether", "diaryl thioether", "thioenolether",
        "thiirane", "thietane", "2H-thiete", "1,3-oxathiolane", "tetrahydrothiophene", "thiane",
        "2H-thiopyran", "4H-thiopyran", "1,3-dithiane", "1,4-dithiane", "1,3,5-trithiane",
        "1,4-thiazine", "thiomorpholine", "4H-1,4-thiazine", "phenothiazine", "phenoxathiine",
        "thiocane", "thiepine", "1,4-thiazepine", "1,4-dithia-7-azaspiro[4.4]nonane",
    },
}

_ACCFG_CARBOXYL_SOURCE = "carboxylic acid"

_RING_GROUPS_NEEDING_ACID_EXCLUSION = {"ether", "thioether", "amine"}

CANONICAL_GROUPS: tuple[str, ...] = tuple(sorted(
    set(ACCFG_GROUP_MAP) | {"carboxylic_acid", "carboxylate", "secondary_amine"}
))

_ACCFG_INSTANCE = None


def _accfg():
    global _ACCFG_INSTANCE
    if _ACCFG_INSTANCE is None:
        here = os.path.dirname(os.path.abspath(__file__))
        if here not in sys.path:
            sys.path.insert(0, here)
        from accfg_vendor.main import AccFG
        _ACCFG_INSTANCE = AccFG(common_fgs=True, heterocycle_fgs=True)
    return _ACCFG_INSTANCE


@functools.lru_cache(maxsize=None)
def _accfg_run(smiles: str) -> dict:
    m = mol(smiles)
    if m is None:
        return {}
    return _accfg().run_mol(m, show_atoms=True)


def _dedupe_overlapping_tuples(tuples: list[tuple[int, ...]]) -> list[tuple[int, ...]]:
    """Collapse tuples that share atoms into one representative per cluster; a no-op when none overlap.

    This is for the case where AccFG returns the same physical group under two names, such as the ester
    of a mixed anhydride.

    The representative must not depend on input order. Callers build their list by iterating
    `ACCFG_GROUP_MAP[name]`, whose value is a `set[str]`, so that order varies with the Python hash
    seed. Clustering itself is order-independent (the clusters are the connected components of the
    overlap graph), so the representative is fixed as the smallest tuple in sort order and the result
    is returned sorted as well.
    """
    if len(tuples) < 2:
        return tuples
    clusters: list[set[int]] = []
    for t in tuples:
        s = set(t)
        merged = [c for c in clusters if c & s]
        for c in merged:
            clusters.remove(c)
            s |= c
        clusters.append(s)
    reps = []
    for c in clusters:
        cands = [t for t in tuples if set(t) <= c]
        if cands:
            reps.append(min(cands))
    return sorted(reps)


def _atom_has_h(smiles: str, atom_idx: int) -> bool:
    m = mol(smiles)
    return m is not None and m.GetAtomWithIdx(atom_idx).GetTotalNumHs() > 0


def _n_atom_indices(smiles: str, atom_tuple: tuple[int, ...]) -> list[int]:
    m = mol(smiles)
    if m is None:
        return []
    return [i for i in atom_tuple if m.GetAtomWithIdx(i).GetSymbol() == "N"]


def _is_secondary_amine_n(smiles: str, atom_idx: int) -> bool:
    m = mol(smiles)
    if m is None:
        return False
    a = m.GetAtomWithIdx(atom_idx)
    return a.GetSymbol() == "N" and a.GetTotalNumHs() == 1 and a.GetDegree() == 2


def full_match_atoms(smiles: str, name: str) -> list[tuple[int, ...]]:
    """Like group_match_atoms, but without the narrowing applied to carboxylic_acid/carboxylate.

    Those two keep their original match (the carbonyl C, the =O and the -OH) instead of the single
    anchor atom used for counting (the -OH oxygen).

    group_shortest_path in structure.py needs this, since it applies the rule "the closest pair of atoms
    between the two groups": the narrowing used for counting would decide in advance that the -OH oxygen
    is the boundary and drop the carbonyl carbon, usually the genuinely closer atom. Every other name
    behaves exactly as in group_match_atoms, secondary_amine excepted, whose one-atom choice identifies
    where the nitrogen is rather than narrowing for counting, so there is nothing broader to restore.
    """
    if name == "carboxylic_acid":
        res = _accfg_run(smiles)
        return [t for t in res.get(_ACCFG_CARBOXYL_SOURCE, []) if _atom_has_h(smiles, t[-1])]
    if name == "carboxylate":
        res = _accfg_run(smiles)
        return [t for t in res.get(_ACCFG_CARBOXYL_SOURCE, []) if not _atom_has_h(smiles, t[-1])]
    return group_match_atoms(smiles, name)


def group_match_atoms(smiles: str, name: str) -> list[tuple[int, ...]]:
    """All matching atom tuples for one name (one of CANONICAL_GROUPS).

    `count_group` and `has_group` are both defined through this single function. The counting semantics
    are already normalised per name: for hydroxyl a 1-tuple is one oxygen atom, for every other group a
    1-tuple is one instance of it.
    """
    res = _accfg_run(smiles)
    if name == "carboxylic_acid":
        return [(t[-1],) for t in res.get(_ACCFG_CARBOXYL_SOURCE, []) if _atom_has_h(smiles, t[-1])]
    if name == "carboxylate":
        return [(t[-1],) for t in res.get(_ACCFG_CARBOXYL_SOURCE, []) if not _atom_has_h(smiles, t[-1])]
    if name == "secondary_amine":
        seen: set[int] = set()
        out = []
        for t in group_match_atoms(smiles, "amine"):
            for idx in _n_atom_indices(smiles, t):
                if idx not in seen and _is_secondary_amine_n(smiles, idx):
                    seen.add(idx)
                    out.append((idx,))
        return out
    if name == "hydroxyl":
        m = mol(smiles)
        if m is None:
            return []
        seen_o: set[int] = set()
        out = []
        for label in ACCFG_GROUP_MAP["hydroxyl"]:
            for t in res.get(label, []):
                for i in t:
                    a = m.GetAtomWithIdx(i)
                    if a.GetSymbol() == "O" and a.GetTotalNumHs() > 0 and i not in seen_o:
                        seen_o.add(i)
                        out.append((i,))
        return out
    if name not in ACCFG_GROUP_MAP:
        raise KeyError(name)
    out = []
    for label in ACCFG_GROUP_MAP[name]:
        out.extend(res.get(label, []))
    if name in _RING_GROUPS_NEEDING_ACID_EXCLUSION:
        claimed = {i for t in group_match_atoms(smiles, "ester") for i in t} | \
                  {i for t in group_match_atoms(smiles, "amide") for i in t} | \
                  {i for t in group_match_atoms(smiles, "urea") for i in t}
        out = [t for t in out if not (set(t) & claimed)]
    out = _dedupe_overlapping_tuples(out)
    return out


# --- Direct 1:1 AccFG coverage ----------------------------------------------------
# ACCFG_GROUP_MAP above folds several AccFG names into one project group, so it has to be written
# by hand. The extended dictionary below copies its names and SMARTS straight from AccFG, so the
# correspondence is 1:1 and can be resolved mechanically. Where the name was turned into a code
# identifier (benzene_ring vs benzene, fg_1_2_diol vs "1,2-diol"), the SMARTS string recovers it.
# A group that does not reach this path is judged by the static SMARTS alone, which carries AccFG's
# pattern but not its overlap resolution.


def _norm_name(s: str) -> str:
    return str(s).strip().lower().replace("_", " ").replace("-", " ")


@functools.lru_cache(maxsize=1)
def _catalog_index() -> tuple[dict[str, str], dict[str, str]]:
    """(normalised name -> AccFG name, SMARTS -> AccFG name). First entry wins on duplicates."""
    by_name: dict[str, str] = {}
    by_smarts: dict[str, str] = {}
    for nm, sm in _accfg().dict_fgs.items():
        by_name.setdefault(_norm_name(nm), nm)
        by_smarts.setdefault(str(sm).strip(), nm)
    return by_name, by_smarts


def resolve_accfg_name(name: str, smarts: str | None = None) -> str | None:
    """The AccFG catalogue name this group corresponds to 1:1, or None.

    ACCFG_GROUP_MAP (the hand-reviewed one-to-many mapping) takes precedence; callers keep that
    order. This path is for groups copied verbatim from AccFG."""
    by_name, by_smarts = _catalog_index()
    hit = by_name.get(_norm_name(name))
    if hit is not None:
        return hit
    if smarts:
        return by_smarts.get(str(smarts).strip())
    return None


def direct_match_atoms(smiles: str, accfg_name: str) -> list[tuple[int, ...]]:
    """Matching atom tuples for one AccFG name, after overlap resolution. For 1:1 groups only, so
    the per-name count normalisation in group_match_atoms does not apply -- with a 1:1
    correspondence one AccFG match already is one instance of the group."""
    return list(_accfg_run(smiles).get(accfg_name, []))


def has_group(smiles: str, name: str) -> bool:
    if name not in CANONICAL_GROUPS:
        raise KeyError(name)
    return len(group_match_atoms(smiles, name)) > 0


def count_group(smiles: str, name: str) -> int:
    if name not in CANONICAL_GROUPS:
        raise KeyError(name)
    return len(group_match_atoms(smiles, name))
