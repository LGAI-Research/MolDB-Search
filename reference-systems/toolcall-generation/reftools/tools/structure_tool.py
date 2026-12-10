"""build_substructure_query and verify_smarts -- building and checking structure queries."""

from __future__ import annotations

from ..domain import structure
from .registry import tool


@tool(
    name="build_substructure_query",
    description=(
        "Turn a semantic requirement into a validated SMARTS. One of six modes:\n"
        " - functional_group: functional group name -> SMARTS\n"
        " - linker: N atoms between groups A and B (any atom [*] + any bond ~ for all bonds) -> SMARTS "
        "(e.g. 7 atoms between sulfone and carbamate = "
        "S(=O)(=O)~[*]~[*]~[*]~[*]~[*]~[*]~[*]~[#7X3][#6](=[OX1])[#8X2H0]). Not fixed to carbon/single bonds.\n"
        " - elements_only: allowed element list -> 'forbidden atom' SMARTS (used as NOT)\n"
        " - ring_at_least: ring of size N or larger -> SMARTS\n"
        " - chain_class: hydrocarbon chain class (straight-chain alkane, etc.) -> validated structure_filters fragment. "
        "Specify via saturated/cyclic/branched (default = straight-chain alkane). Put the returned structure_filters into search as-is.\n"
        " - compound_class: a named COMPOUND CLASS (paraffin, fatty alcohol, fatty acid, fatty acid ester, wax "
        "ester, fatty amine, fatty amide, long_chain) -> validated structure_filters fragment. "
        "min_chain sets how many chain carbons count as long (default 8; raise it when "
        "the user means a longer chain).\n"
        " - describe: a structure that has NO name in the catalogue, written out in words -> SMARTS. "
        "Use it when functional_group returned 'unknown' and you would otherwise hand-write the "
        "pattern, e.g. description=\"a spiro carbon shared by two rings\". A separate model, given "
        "nothing but that one description, specifies the structure atom by atom, writes a SMARTS and "
        "test molecules, and the pattern is then applied to those molecules with RDKit; it sees the "
        "real results and corrects itself. Read 'rdkit_check' in the result before you use the "
        "pattern - one that matches none of them is wrong even though it parses.\n"
        "   ⚠ This mode alone takes tens of seconds and its answer can vary between calls; the "
        "other five are instant and fixed. If the structure HAS a catalogue name, functional_group "
        "is faster and more accurate, and describe falls back to it automatically when the "
        "description turns out to be a known name.\n"
        "   ⚠ It reads the words you send, so a term whose chemical meaning is narrower than it "
        "sounds can come back too wide. Give the defining relation rather than the term alone "
        "when you know it, and check 'rdkit_check' and the returned row count against what you "
        "expect before you search on it.\n"
        "For hand-made SMARTS, verifying intent with verify_smarts is recommended."
        "\nStatus values this tool can return. 'ok': a SMARTS was built (read valid/reason as well). 'unknown': (mode=functional_group) that group name is not in the catalogue. 'error': an argument was unusable - an unknown element symbol, a negative n_atoms_between, or a SMARTS that does not parse. If a required argument for the chosen mode is missing, the result carries an 'error' field and no 'status' at all."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "mode": {"type": "string",
                     "enum": ["functional_group", "linker", "elements_only",
                              "ring_at_least", "chain_class", "compound_class", "describe"]},
            "functional_group": {"type": "string", "description": "mode=functional_group"},
            "description": {"type": "string",
                            "description": "mode=describe: the structure in words, as the request "
                                           "put it. One structure per call. Say what each atom is "
                                           "and how they are joined; leave open what the request "
                                           "left open."},
            "group_a": {"type": "string", "description": "first group for mode=linker"},
            "group_b": {"type": "string", "description": "second group for mode=linker"},
            "n_atoms_between": {"type": "integer", "description": "mode=linker: number of atoms between (exactly N)"},
            "atom": {"type": "string", "default": "*",
                      "description": "mode=linker: a SMARTS atom primitive restricting what the atoms "
                                     "BETWEEN may be. Default '*' = any element (the path may run "
                                     "through N/O/S). When the request restricts the in-between atoms, "
                                     "pass that restriction here: one element as its atomic number "
                                     "(\"#6\"), or several separated by commas (\"#6,#7,#8\") when more "
                                     "than one is allowed. Use the atomic-number form rather than a bare "
                                     "symbol - a bare uppercase symbol (\"C\") means the ALIPHATIC form "
                                     "only and silently misses paths that run through an aromatic ring. "
                                     "If you do not restrict it, the restriction is lost and you must "
                                     "not claim it in the answer."},
            "elements": {"type": "array", "items": {"type": "string"},
                         "description": "allowed elements for mode=elements_only (e.g. [\"C\",\"H\",\"O\"])"},
            "min_ring_size": {"type": "integer", "description": "mode=ring_at_least"},
            "saturated": {"type": "boolean", "default": True,
                          "description": "mode=chain_class: saturated (no double/triple bonds)"},
            "cyclic": {"type": "boolean", "default": False,
                       "description": "mode=chain_class: whether rings are allowed (default acyclic)"},
            "branched": {"type": "boolean", "default": False,
                         "description": "mode=chain_class: whether branching is allowed (default unbranched = straight chain)"},
            "compound_classes": {"type": "array", "items": {"type": "string"},
                                 "description": "mode=compound_class: the class name(s) "
                                                "(the accepted names are listed in this tool's description)."},
            "min_chain": {"type": "integer",
                          "description": "mode=compound_class: minimum number of chain carbons that counts as "
                                         "'long' (default 8; it is a lower bound, so longer chains still match)"},
        },
        "required": ["mode"],
    },
)
def build_substructure_query(mode, functional_group=None, group_a=None, group_b=None,
                             n_atoms_between=None, atom="*", elements=None, min_ring_size=None,
                             saturated=True, cyclic=False, branched=False,
                             compound_classes=None, min_chain=None, description=None,
                             seed=None):
    if mode == "functional_group":
        return structure.resolve_group(functional_group)
    if mode == "describe":
        if not str(description or "").strip():
            return {"error": "describe requires a description."}
        named = structure.resolve_group(description)
        if named.get("status") == "ok":
            named["route"] = "catalogue"
            named["note"] = ("That description is a known group name, so the catalogue answered it "
                             "directly - faster and exact. No separate model was called.")
            return named
        from ..domain import smartsgen
        return smartsgen.describe_to_smarts(description, seed=seed)
    if mode == "linker":
        if group_a is None or group_b is None or n_atoms_between is None:
            return {"error": "linker requires group_a, group_b, and n_atoms_between."}
        return structure.linker_smarts(group_a, group_b, int(n_atoms_between), atom=atom or "*")
    if mode == "elements_only":
        if not elements:
            return {"error": "elements_only requires an elements list."}
        return structure.elements_only(elements)
    if mode == "ring_at_least":
        if min_ring_size is None:
            return {"error": "ring_at_least requires min_ring_size."}
        return structure.ring_at_least(int(min_ring_size))
    if mode == "chain_class":
        return structure.chain_class(saturated=bool(saturated), cyclic=bool(cyclic),
                                     branched=bool(branched))
    if mode == "compound_class":
        names = compound_classes or ([functional_group] if functional_group else None)
        if not names:
            return {"error": "compound_class requires compound_classes (a list of class names).",
                    "known_classes": sorted(structure.COMPOUND_CLASSES)}
        return structure.compound_class(
            names, min_chain=int(min_chain) if min_chain else structure.DEFAULT_MIN_CHAIN)
    return {"error": f"unknown mode: {mode}"}


@tool(
    name="verify_smarts",
    description=("Check whether a SMARTS is (a) syntactically valid and (b) matches as intended using example molecules. "
                 "positive_examples must match and negative_examples must not match. "
                 "Use this to verify intent before using a hand-made SMARTS in a search."
                 "\nStatus values this tool can return. 'ok': the SMARTS parses. Whether it matches what you MEANT is not in status - read intent_ok, positive_all_match and negative_all_reject for that. 'invalid_smarts': the SMARTS does not parse (reason says why)."),
    input_schema={
        "type": "object",
        "properties": {
            "smarts": {"type": "string"},
            "positive_examples": {"type": "array", "items": {"type": "string"},
                                  "description": "molecule SMILES that must match"},
            "negative_examples": {"type": "array", "items": {"type": "string"},
                                  "description": "molecule SMILES that must not match"},
        },
        "required": ["smarts"],
    },
)
def verify_smarts(smarts, positive_examples=None, negative_examples=None):
    return structure.verify_smarts(smarts, positive_examples, negative_examples)
