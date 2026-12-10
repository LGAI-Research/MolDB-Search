"""Molecular structure editing and generation through deterministic RDKit substitution.

This is not search: it edits a given molecule to produce a new SMILES. The model never rewrites
a SMILES by hand -- the harness performs the substitution and validates it with RDKit.

Routing matters here:
  - "generate the SMILES for X with its alcohol replaced by Y" -> this module (a new structure)
  - "find molecules whose alcohol is replaced by Y" -> search.search_molecules (an existing molecule)
"""

from __future__ import annotations

import random
from typing import Any

from rdkit import Chem, RDLogger

from . import structure

RDLogger.DisableLog("rdApp.*")

_REMOVE = {
    "hydroxyl": "[OX2H]", "alcohol": "[OX2H]", "oh": "[OX2H]",
    "수산기": "[OX2H]", "하이드록실": "[OX2H]", "알코올": "[OX2H]",
    "amine": "[NX3;!$(NC=O);!$(N=*)]", "아민": "[NX3;!$(NC=O);!$(N=*)]",
    "thiol": "[SX2H]", "싸이올": "[SX2H]", "티올": "[SX2H]",
    "carboxyl": "[CX3](=O)[OX2H1]", "카르복실": "[CX3](=O)[OX2H1]",
    "aldehyde": "[CX3H1]=O", "알데하이드": "[CX3H1]=O",
    "nitro": "[$([NX3](=O)=O),$([NX3+](=O)[O-])]", "니트로": "[$([NX3](=O)=O),$([NX3+](=O)[O-])]",
    "halogen": "[F,Cl,Br,I]", "할로겐": "[F,Cl,Br,I]",
}

_TO = {
    "amine": "N", "아민": "N", "nh2": "N", "primary amine": "N",
    "thiol": "S", "싸이올": "S", "티올": "S", "sh": "S",
    "hydroxyl": "O", "alcohol": "O", "수산기": "O", "하이드록실": "O",
    "fluoro": "F", "fluorine": "F", "불소": "F", "f": "F",
    "chloro": "Cl", "chlorine": "Cl", "염소": "Cl", "cl": "Cl",
    "bromo": "Br", "bromine": "Br", "브롬": "Br", "br": "Br",
    "iodo": "I", "iodine": "I", "요오드": "I", "i": "I",
    "methoxy": "OC", "메톡시": "OC", "ether": "OC", "에테르": "OC",
    "methyl": "C", "메틸": "C",
    "cyano": "C#N", "nitrile": "C#N", "시아노": "C#N", "니트릴": "C#N",
    "carboxyl": "C(=O)O", "카르복실": "C(=O)O",
    "hydrogen": "[H]", "제거": "[H]", "수소": "[H]",
}

_RANDOM_TO_POOL = ["amine", "thiol", "hydroxyl", "fluoro", "chloro", "bromo",
                   "iodo", "methoxy", "methyl", "cyano", "carboxyl"]
_DEFAULT_N_CHOICES = 5

GEN_CAVEAT = ("The generated SMILES is a deterministically edited and validated 'virtual structure'. "
              "It does not mean it actually exists in the DB; if you need properties, check with lookup_molecule/search_molecules.")


def _resolve_remove(replace: str) -> str | None:
    if not replace:
        return None
    rg = structure.resolve_group(replace)
    if rg["status"] == "ok":
        return rg["smarts"]
    return _REMOVE.get(str(replace).strip().lower())


def _resolve_to(to: str) -> tuple[str, str]:
    """Return (label, fragment_smiles): map a known group name, otherwise try the string itself as a fragment SMILES."""
    key = str(to).strip().lower()
    if key in _TO:
        return (str(to), _TO[key])
    return (str(to), str(to))


def _frag_mol(frag: str):
    m = Chem.MolFromSmiles(frag)
    if m is None:
        m = Chem.MolFromSmarts(frag)
    return m


def substitute_group(smiles: str, replace: str = "hydroxyl", to=None,
                     replace_smarts: str | None = None,
                     n_choices: int = _DEFAULT_N_CHOICES, seed=None) -> dict[str, Any]:
    """Generate a new SMILES from smiles with one functional group (replace) substituted by another (to).

    replace names the group to detach (hydroxyl, an alcohol -OH, by default), or replace_smarts
    specifies it directly. to names the group or gives the fragment SMILES to attach; when it is
    omitted, n_choices substituents are drawn at random from a pool of representative substituents
    (_RANDOM_TO_POOL) rather than from a fixed list, so the result differs from call to call, and
    passing seed makes that draw reproducible. The substitution itself is deterministic for each
    chosen substituent; the randomness lies only in which substituents are chosen. The SMILES in
    results[].smiles are collected as grounding evidence, so a generated structure is not mistaken
    for a fabricated one.
    """
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return {"status": "error", "reason": f"Cannot parse the input SMILES: {smiles}"}
    remove_sm = replace_smarts or _resolve_remove(replace)
    if not remove_sm:
        return {"status": "error",
                "reason": f"Unknown functional group to replace: '{replace}'. Specify it directly with replace_smarts."}
    q = Chem.MolFromSmarts(remove_sm)
    if q is None:
        return {"status": "error", "reason": f"Invalid removal SMARTS: {remove_sm}"}
    matches = mol.GetSubstructMatches(q)
    if not matches:
        return {"status": "not_found",
                "reason": f"The input molecule does not contain '{replace}' ({remove_sm}).",
                "input": Chem.MolToSmiles(mol)}
    input_canon = Chem.MolToSmiles(mol)

    random_note = None
    if to:
        to_list = [to]
    else:
        pool = list(_RANDOM_TO_POOL)
        k = max(1, min(int(n_choices), len(pool)))
        to_list = random.Random(seed).sample(pool, k)
        random_note = f"to not specified -> randomly selected {k} of {len(pool)} representative substituents: {', '.join(to_list)}"
    subs: list[dict] = []
    warnings: list[str] = []
    for t in to_list:
        label, frag = _resolve_to(t)
        rep = _frag_mol(frag)
        if rep is None:
            warnings.append(f"Could not parse substituent '{t}', skipped")
            continue
        try:
            prods = Chem.ReplaceSubstructs(mol, q, rep, replaceAll=True)
        except Exception as e:  # noqa: BLE001
            warnings.append(f"'{t}' substitution failed: {e}")
            continue
        outs = []
        for p in prods:
            try:
                Chem.SanitizeMol(p)
                outs.append(Chem.MolToSmiles(p))
            except Exception:  # noqa: BLE001
                continue
        for s in dict.fromkeys(outs):
            if s == input_canon:
                continue
            subs.append({"to": label, "smiles": s})

    if not subs:
        return {"status": "error", "reason": "Could not produce any valid substitution result.",
                "warnings": warnings, "input": input_canon}
    out = {"status": "ok",
           "input": input_canon,
           "replaced": replace, "sites": len(matches),
           "results": subs,
           "warnings": warnings,
           "caveat": GEN_CAVEAT}
    if random_note:
        out["note"] = random_note
    return out
