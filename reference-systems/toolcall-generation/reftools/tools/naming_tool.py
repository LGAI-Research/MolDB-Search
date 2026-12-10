"""resolve_molecule_name -- a name to a structure (SMILES, InChIKey)."""

from __future__ import annotations

from ..domain import naming
from .registry import tool


@tool(
    name="resolve_molecule_name",
    description=("Convert a molecule name or CAS number (e.g. quinoline, caprolactam, TNT, 62-56-6) "
                 "into SMILES/InChIKey (CACTUS also resolves CAS numbers). "
                 "The DB has no name column, so name-based queries (similarity/specific molecule) must first get the structure with this tool. "
                 "Even if lookup_molecule(cas=) is not_found in the DB, the structure can be obtained here (CACTUS/PubChem). "
                 "If the name is not in English (or is an abbreviation), convert it to the standard English name (e.g. BPA -> bisphenol A). "
                 "CACTUS first, PubChem fallback."
                 "\nStatus values this tool can return. 'ok': a structure was resolved for the name. 'not_found': no structure could be resolved for it. 'error': the name was empty."),
    input_schema={
        "type": "object",
        "properties": {"name": {"type": "string", "description": "Molecule name or CAS number"}},
        "required": ["name"],
    },
)
def resolve_molecule_name(name):
    return naming.resolve_name(name)
