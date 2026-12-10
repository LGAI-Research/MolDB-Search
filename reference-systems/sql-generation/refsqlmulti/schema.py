"""Render the schema prompt that the SQL-writing configurations receive.

Everything here is generated from the agent's own catalogues, so that no table has to be
written out by hand and kept in step with them.

What it supplies: the tables and their join key; every property column with its code, name
and storage unit; which columns have an uncertainty sibling and which do not; the derived
formulas that can actually be computed; the unsupported property groups; the functional-group
SMARTS table; the cartridge operators; which indexes exist; and the executor's constraints.
"""

from __future__ import annotations

import sys
from pathlib import Path

# This configuration reads its property and functional-group catalogues from the agent
# package, which sits at <root>/agent.
AGENT_ROOT = Path(__file__).resolve().parents[3] / "agent"
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from src.domain import properties, structure       # noqa: E402


def _property_table() -> str:
    lines = []
    for code, meta in properties.PROPERTIES.items():
        unit = meta.get("db_unit") or "-"
        std = "yes" if properties.has_std(code) else "NO"
        lines.append(f'  d."{code}"{"":<{max(0, 6 - len(code))}}  {meta["name"]:<34} '
                     f'unit={unit:<14} has_{code}_std={std}')
    return "\n".join(lines)


def _derived_table() -> str:
    lines = []
    for d in properties.list_derived():
        if not d.get("computable"):
            continue
        lines.append(f"  {d['name']:<34} = {d['formula']}")
    return "\n".join(lines)


def _unsupported() -> str:
    try:
        names = sorted(properties.list_unsupported())
    except Exception:                                    # noqa: BLE001
        names = []
    if names and isinstance(names[0], dict):
        names = sorted(n.get("name") or n.get("code") or str(n) for n in names)
    return ", ".join(str(n) for n in names) or "(none listed)"


def _group_table() -> str:
    lines = []
    for name in sorted(structure.FUNCTIONAL_GROUPS):
        entry = structure.FUNCTIONAL_GROUPS[name]
        judgement = entry["smarts"] if isinstance(entry, dict) else str(entry)
        anchor = structure.ANCHOR_SMARTS.get(name)
        if anchor:
            lines.append(f"  {name:<20} {anchor:<34} "
                         f"# broad anchor: matches every molecule with the group, plus some without")
        else:
            lines.append(f"  {name:<20} {judgement}")
    return "\n".join(lines)


HEADER = """You translate one natural-language request about a molecular database into ONE SQL
statement. Output the SQL and nothing else: no prose, no explanation, no markdown fence.

Every property value in this database is a prediction from an AI model, not a measured value."""

TABLES = """## Tables

  molecules                  m    one row per molecule
  molecule_properties_dense  d    one row per molecule, all property columns
  join key                        m.id = d.molecule_id

  m.id        bigint     primary key, and the identifier the answer is judged on
  m.smiles    text       canonical SMILES
  m.inchikey  text       InChIKey
  m.cas_id    text       CAS registry number, may be NULL
  m.cid       bigint     PubChem CID, may be NULL
  m.mol       mol        RDKit cartridge molecule (GiST indexed)
  m.mfp2      bfp        RDKit Morgan bit-vector fingerprint (GiST indexed)

There is NO name column. A request naming a substance in words (a trade name, an
abbreviation, a common alias or a systematic name) cannot be resolved by a lookup in this
database; if you want such a molecule you must supply its structure yourself, e.g.
  WHERE m.mol @> 'O=[N+]([O-])c1ccccc1'::qmol
or match m.smiles / m.inchikey / m.cas_id exactly when you know the value.

There is NO molecular-formula column. d."mw" is the MONOISOTOPIC mass (built from the most
common isotope of each element), not the average molecular weight. A formula request has to
be expressed as a mass window on d."mw"; isotope-labelled entries fall outside such a window."""

INDEXES = """## Indexes

Each property column has a partial btree index (WHERE <col> IS NOT NULL). m.mol and m.mfp2
have GiST indexes. m.id is the primary key; m.inchikey, m.cas_id and m.cid are indexed."""

CARTRIDGE = """## RDKit cartridge operators and functions available

  m.mol @> 'SMARTS'::qmol            substructure match (GiST indexed)
  m.mol @> 'SMILES'::mol             substructure match with a SMILES pattern
  substruct_count(m.mol, 'SMILES'::mol, true)
                                     how many times a substructure occurs in a molecule
  mol_numatoms(m.mol)                how many atoms the molecule has, hydrogens included
  mol_numheavyatoms(m.mol)           how many atoms except hydrogens
  mol_numrings(m.mol)                how many rings
  mol_numaromaticrings(m.mol)        how many aromatic rings
  mol_numheteroatoms(m.mol)          how many atoms are neither carbon nor hydrogen
  mol_from_smiles('SMILES'::cstring) build a mol value
  morganbv_fp(mol)                   Morgan bit-vector fingerprint
  tanimoto_sml(bfp, bfp)             Tanimoto similarity as a number in [0,1]
  m.mfp2 % morganbv_fp(...)          similarity match against a session threshold

NOTE on substruct_count: its second argument is a `mol`, not a `qmol` - it takes a SMILES
pattern and there is no SMARTS form of it. So an occurrence count is available only for patterns
you can write as SMILES; a SMARTS pattern can be tested for presence with `@>` but not counted.
The third argument (uniquify) should be true so symmetry-equivalent matches are not double-counted.

NOTE on similarity: the `%` operator compares against a session setting
(rdkit.tanimoto_threshold) that a SELECT cannot change, so its cutoff is the server default
(0.5) whatever you intend. To choose your own cutoff, write it as a number:
  WHERE tanimoto_sml(m.mfp2, morganbv_fp(mol_from_smiles('O=C(c1ccccc1)c1ccccc1'))) >= 0.4
This does not use the fingerprint index, so add other narrowing conditions or a LIMIT."""

EXECUTOR = """## What the executor accepts

  * The statement must START with SELECT or WITH (a leading "(" is allowed only as "(SELECT").
  * Exactly one statement. No semicolon-separated batches.
  * These words are rejected anywhere outside a single-quoted string, including inside
    double-quoted identifiers: insert, update, delete, drop, alter, create, truncate, grant,
    revoke, copy, merge, call, do, vacuum, analyze, reindex, refresh, comment, set, reset,
    begin, commit, rollback, savepoint, listen, notify, prepare, execute, declare, fetch,
    lock, cluster, import.
      - so: no SET, no EXPLAIN, no FETCH FIRST n ROWS ONLY (use LIMIT), no "AS \\"set\\"".
  * OFFSET and column names containing those words as substrings are fine.
  * Use LIMIT only when the request limits HOW MANY MOLECULES it wants returned. A number that
    belongs to a condition ON each molecule is a different thing and must never become a LIMIT:
    an atom count, a functional-group count, a property bound and the like say which molecules
    qualify, not how many of them to show. If the request puts no number on the size of the
    answer, write no LIMIT. Wanting the answer to be 'manageable' or 'representative' is never
    a reason to bound a query -- not with LIMIT, not with an mw range, not with any other
    condition the request did not state. The number of rows that come back is capped anyway.
    A bound you add for that reason silently drops correct matches and the reader cannot tell.

Read-only is enforced by the session as well, so a write would fail even if it parsed."""

TASK = """## Your task

Write one SELECT that returns the molecules the request asks for. Select m.id first; add
m.smiles and any property columns that help. If the request asks for a count or an average,
return that aggregate instead and make the number the only value you select.

A requirement stated in words ('low polarizability', 'highly water-soluble') is a CONDITION,
not an ordering, and YOU choose its THRESHOLD. Do not take that threshold from the data:
judge what the stated use requires and set it yourself. Never express such a requirement as
ORDER BY -- a sort filters nothing, so a requirement written as one silently disappears.

A requirement this database cannot express directly is a different case: you may put a PROXY
condition in its place -- a condition on a column this database does have, chosen because
physics or chemistry ties it to what was asked. Choose it by going over everything this
database offers -- every row of '## Property columns', and every quantity derivable from those
columns as '## Quantities you must compute from the property columns' sets out -- and asking of
each what it measures and whether physics or chemistry ties it to the requirement; the nearest
proxy is often not the first column that comes to mind. Carry the requirement's direction
across: from that same physics, work out whether the proxy rises or falls as the requested
quantity rises, then put the bound on the side that keeps what was wanted. A bound whose side
you cannot derive that way is a condition of your own, not an approximation of theirs -- do not
apply it. If nothing in this database is related for a reason you can state, do not invent a
filter at all.
Output only the SQL."""


MULTI_STEP = """## Working across several steps

You will be shown the result of each query (columns, the first rows, and the total row count),
and you may then write another query. Two forms of reply are accepted:

  * a SELECT  -- run another query, because you still need something you do not have yet.
  * no SQL at all -- you are done. Write your answer in prose. This ends the task.

Write the answer form as soon as the result you have satisfies the request. Do not keep querying
after that.

When you write that prose answer, state any PROXY condition you used: tag it '(proxy)', name the
requirement it stands in for, and say plainly that the two are not equivalent."""


def build_prompt(multi_step: bool = False) -> str:
    """Build the system prompt for the SQL-writing configuration. With multi_step, a termination
block is appended.

Domain knowledge that is usable without tools is given to this configuration as well; what
differs is whether it arrives in the prompt or through a tool call.
    """
    parts = [
        HEADER,
        TABLES,
        "## Property columns\n\n"
        "The 8 columns without a _std sibling are computed from the structure; the other 30 are\n"
        "AI predictions and carry <code>_std (the model's uncertainty). Selecting a _std column\n"
        "that does not exist is an error.\n\n" + _property_table(),
        "## Quantities you must compute from the property columns\n"
        "   (these are examples of that form, not a closed list: any quantity that can be\n"
        "    written as arithmetic over the '## Property columns' columns can be filtered\n"
        "    on in SQL)\n\n"
        + _derived_table(),
        "## Functional groups as SQL substructure patterns\n\n"
        "Use these with m.mol @> '<pattern>'::qmol. Patterns marked as broad anchors match every\n"
        "molecule that has the group and some that do not.\n\n" + _group_table(),
        INDEXES,
        CARTRIDGE,
        EXECUTOR,
        TASK,
    ]
    if multi_step:
        parts.append(MULTI_STEP)
    return "\n\n".join(parts)


__all__ = ["build_prompt"]
