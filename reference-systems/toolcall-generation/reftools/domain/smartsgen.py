# -*- coding: utf-8 -*-
"""Turn a free-text description of a structure into a SMARTS, written by a separate model with
an empty context and checked with RDKit.

The structure-query builder's other modes all require the model to already know a name: a
functional group, an element list, a count, a class. This mode covers a structure the
catalogue does not name.

Generation and judgement are separated. The separate model writes a pattern and its own test
molecules; the pattern is applied to those molecules with RDKit, and the real match results
are handed back so the model can correct itself.

This is the last resort in a three-step fallback: the core catalogue first, then the
extended catalogue, then here. Code, not the model, chooses that branch.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Any

from . import structure

DEFAULT_BASE_URL = "http://127.0.0.1:8001/v1"   # the auxiliary model: a second server,
                                                # same model id, serving only this call.
                                                # Override with SUBLLM_BASE_URL.
DEFAULT_MODEL = "google/gemma-4-31B-it"
DEFAULT_TIMEOUT = 600.0
MAX_TOKENS = 3000

_TEMPLATE = """You will write one SMARTS pattern.

SMARTS primitives you may use:

  atoms   *          any atom
          C / c      aliphatic / aromatic carbon (same for other elements)
          [#n]       atomic number n, aliphatic or aromatic
          Hn         exactly n attached hydrogens
          Xn         exactly n total connections, counting hydrogens
          Dn         exactly n connections to non-hydrogen atoms
          vn         total bond order n
          Rn         atom is in n rings; R0 means not in any ring
          rn         atom is in a ring of size n
          +n / -n    formal charge
  bonds   -  =  #    single, double, triple
          :          aromatic
          ~          any bond
          @  / !@    ring bond / non-ring bond
  logic   !          not
          ,          or
          &  / ;     and (high / low precedence)
  nested  [$(...)]   an atom whose surroundings match the pattern inside

  Atom primitives go inside [ ]. Bond symbols go BETWEEN two atoms and are
  never written inside [ ] - inside brackets @ means chirality, not a ring
  bond, so [!@] is an atom, not a bond, and inserts a phantom atom into your
  pattern. Write C!@C, not C[!@]C.

A user asks for molecules that contain {structure}.

Work through this, then answer.

Step 1. Specify the requested structure atom by atom, in words. Number the
        atoms. For each atom, state: element; aromatic or aliphatic; attached
        hydrogens; connections; whether it is in a ring; formal charge. For
        each bond between two of those atoms, state: bond order, and whether
        the bond is in a ring.
        Xn and Dn are different questions. If the request constrains how many
        neighbours an atom has, say whether hydrogens count toward that number.
        State only what the request constrains. Where the request leaves an
        item open, write OPEN. Do not invent a constraint the request did not
        ask for - an invented constraint throws away molecules the user wants.

Step 2. For each constrained item in Step 1, write the primitive that
        expresses it. If an item has no primitive above, write MISSING.
        Do not substitute a looser primitive for one the request constrains.

Step 3. Assemble the primitives into one SMARTS. Every primitive you wrote in
        Step 2 must appear in it, character for character. No OPEN item may
        appear in it. Then read the SMARTS back and list the primitives it
        actually contains, so you can see whether any went missing.

Step 4. Write test molecules, as SMILES. Every molecule must be distinct.
        4a. Five molecules that MUST match.
        4b. For each constrained item in Step 1, two molecules that MUST NOT
            match because of that item alone, and that differ from each other.
            The test each one has to pass: delete the primitive for that item
            from the SMARTS, and the molecule must match the shortened pattern
            while still failing the full one.
            If no molecule can do that, the item is constraining nothing that
            the rest of the pattern does not already constrain - drop it from
            Step 1 and from the SMARTS, and say so.

Step 5. Apply your SMARTS to each molecule of Step 4 by hand and write match
        or no-match. If any result disagrees with Step 4, your SMARTS is
        wrong: correct it and repeat Step 5.
        Read every atom of your SMARTS aloud in order before you decide. A
        pattern that matches none of your Step 4a molecules is always wrong:
        it will return nothing and raise no error, which is the worst outcome
        there is. If that happens, the usual cause is an extra atom you did
        not mean to write.

Decision rule: answer IMPOSSIBLE only if Step 2 produced a MISSING item, or if
the request constrains the molecule as a whole rather than a part of it.
Needing several primitives, an explicit hydrogen count, an explicit connection
count, or a ring/chain distinction is NOT a reason to answer IMPOSSIBLE.

End your reply with exactly one line, and nothing after it:
FINAL: <SMARTS>
or
FINAL: IMPOSSIBLE: <what cannot be expressed>"""

_FEEDBACK = (
    "Your SMARTS was applied to the test molecules you wrote, with RDKit. These are the real "
    "results, not a simulation:\n{table}\n\nCompare each against what you intended in Step 4. "
    "If every one agrees, repeat the same FINAL line. If any disagrees, the SMARTS is wrong - "
    "correct it. End with exactly one FINAL line and nothing after it."
)

_FINAL_RE = re.compile(r"^[ \t]*FINAL[ \t]*:[ \t]*(.+?)[ \t]*$", re.IGNORECASE | re.MULTILINE)
_TOKEN_RE = re.compile(r"[A-Za-z0-9@+\-\[\]\(\)=#/\\%]{2,}")
_STOPWORDS = {"no", "match", "smiles", "step", "4a", "4b", "final", "impossible"}


def _chat(messages: list[dict], *, base_url=None, model=None, timeout=None, seed=None) -> dict:
    base = (base_url or os.environ.get("SUBLLM_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
    payload: dict[str, Any] = {"model": model or os.environ.get("SUBLLM_MODEL") or DEFAULT_MODEL,
                               "messages": messages, "max_tokens": MAX_TOKENS, "temperature": 0.0}
    if seed is not None:
        payload["seed"] = int(seed)
    req = urllib.request.Request(base + "/chat/completions",
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout or DEFAULT_TIMEOUT) as f:
            d = json.load(f)
        return {"status": "ok", "text": d["choices"][0]["message"]["content"], "endpoint": base}
    except Exception as e:                                    # noqa: BLE001
        return {"status": "unavailable", "text": "", "endpoint": base,
                "reason": f"{type(e).__name__}: {e}"}


def parse_final(reply: str) -> dict:
    """Parse the trailing FINAL line into a SMARTS, an impossibility, or nothing."""
    hits = _FINAL_RE.findall(reply or "")
    if not hits:
        return {"kind": "none"}
    line = hits[-1].strip().rstrip(".").strip("`").strip()
    if line.upper().startswith("IMPOSSIBLE"):
        return {"kind": "impossible", "line": line,
                "missing": line.split(":", 1)[1].strip() if ":" in line else ""}
    return {"kind": "smarts", "line": line, "smarts": line}


def test_molecules(reply: str, limit: int = 16) -> list[str]:
    """Collect the SMILES the model wrote as its own test molecules.

They are not split into those that should and should not match: what is handed back is the
real matching result, not a label guessed from the model's formatting.
    """
    from rdkit import Chem, RDLogger
    RDLogger.DisableLog("rdApp.*")
    seg = reply or ""
    i = re.search(r"(?im)^\s*#*\s*\**\s*(step\s*)?4", seg)
    j = re.search(r"(?im)^\s*#*\s*\**\s*(step\s*)?5", seg)
    if i:
        seg = seg[i.start(): j.start() if j and j.start() > i.start() else len(seg)]
    out: list[str] = []
    seen: set[str] = set()
    for tok in _TOKEN_RE.findall(seg):
        t = tok.strip("`.,;:")
        if len(t) < 2 or t.lower() in _STOPWORDS or t in seen:
            continue
        m = Chem.MolFromSmiles(t)
        if m is not None and m.GetNumAtoms() >= 2:
            seen.add(t)
            out.append(t)
            if len(out) >= limit:
                break
    return out


def _apply(smarts: str, smiles_list: list[str]) -> list[dict]:
    from rdkit import Chem, RDLogger
    RDLogger.DisableLog("rdApp.*")
    patt = Chem.MolFromSmarts(smarts) if smarts else None
    if patt is None:
        return []
    out = []
    for s in smiles_list:
        m = Chem.MolFromSmiles(s)
        if m is not None:
            out.append({"smiles": s, "matches": bool(m.HasSubstructMatch(patt))})
    return out


def describe_to_smarts(description: str, *, base_url=None, model=None, seed=None,
                       timeout=None) -> dict[str, Any]:
    """Turn a description into a SMARTS in two passes: the model writes one, RDKit applies it to
the model's own test molecules, and the model corrects it from the real results.

Returns the pattern, whether it is valid, which route produced it, how many passes ran, and
the RDKit check itself, so the caller can see the evidence rather than trust the pattern.
    """
    desc = str(description or "").strip()
    if not desc:
        return {"status": "error", "reason": "describe requires a description."}

    p1 = _chat([{"role": "user", "content": _TEMPLATE.format(structure=desc)}],
               base_url=base_url, model=model, seed=seed, timeout=timeout)
    if p1["status"] != "ok":
        return {"status": "unavailable", "route": "unavailable", "reason": p1.get("reason"),
                "note": ("The separate model could not be reached, so no SMARTS was written. "
                         "Do not treat that as 'impossible' - name the group for "
                         "mode=functional_group if it has a name, or write the SMARTS yourself.")}
    f1 = parse_final(p1["text"])
    if f1["kind"] == "impossible":
        return {"status": "ok", "route": "impossible", "smarts": None, "valid": False,
                "impossible": True, "missing": f1.get("missing"), "work": p1["text"],
                "note": ("It judged the structure inexpressible as a SMARTS. That is a verdict on "
                         "SMARTS, not on the search: a property or count condition may still "
                         "express what the user asked for.")}
    if f1["kind"] == "none":
        return {"status": "no_final_line", "route": "sub_llm_1pass", "smarts": None,
                "valid": False, "work": p1["text"],
                "note": "No FINAL line came back. Read 'work' and decide for yourself."}

    mols = test_molecules(p1["text"])
    table = _apply(f1["smarts"], mols)
    out: dict[str, Any] = {"status": "ok", "passes": 1, "route": "sub_llm_1pass",
                           "smarts": f1["smarts"], "rdkit_check": table}
    if table:
        p2 = _chat([{"role": "user", "content": _TEMPLATE.format(structure=desc)},
                    {"role": "assistant", "content": p1["text"]},
                    {"role": "user", "content": _FEEDBACK.format(
                        table=json.dumps({"smarts": f1["smarts"], "results": table},
                                         ensure_ascii=False)[:2000])}],
                   base_url=base_url, model=model, seed=seed, timeout=timeout)
        if p2["status"] == "ok":
            f2 = parse_final(p2["text"])
            if f2["kind"] == "smarts":
                out.update({"passes": 2, "route": "sub_llm_2pass", "smarts": f2["smarts"],
                            "changed_after_rdkit": f2["smarts"] != f1["smarts"],
                            "smarts_pass1": f1["smarts"]})
                out["rdkit_check"] = _apply(f2["smarts"], mols)
            out["work2"] = p2["text"]
    v = structure.validate_smarts(out["smarts"])
    out["valid"] = bool(v.get("valid"))
    if not out["valid"]:
        out["reason"] = v.get("reason")
    out["work"] = p1["text"]
    out["note"] = ("'smarts' was written by a separate model that saw only this one description, "
                   "then checked against its own test molecules with RDKit ('rdkit_check'). "
                   "Read the check before you use it: a pattern that matches none of them is "
                   "wrong even though it parses.")
    return out
