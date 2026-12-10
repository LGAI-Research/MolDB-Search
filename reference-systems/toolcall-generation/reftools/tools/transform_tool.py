"""transform_molecule -- edit a given molecule into a new SMILES. This does not search."""

from __future__ import annotations

from ..domain import transform
from .registry import tool


@tool(
    name="transform_molecule",
    description=(
        "Substitute a specific functional group of a given molecule (SMILES) with another to **generate a new SMILES** "
        "(structure editing/generation, not a DB search). Substitutes deterministically with RDKit and validates validity. "
        "Example: a structure with a molecule's alcohol (-OH) changed to amine/halogen/ether, etc. "
        "replace = the functional group to remove (default hydroxyl = alcohol -OH, carbon skeleton kept), "
        "to = the functional group to attach (name or fragment SMILES; if omitted, randomly picks several representative substituents and returns them). "
        "If you mean 'find/search the DB for a substance with such a structure', use search_molecules, not this tool."
        "\nStatus values this tool can return. 'ok': the substitution was made. 'not_found': the input molecule does not contain the group you asked to replace, so nothing was substituted. 'error': the input SMILES or SMARTS could not be parsed."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "smiles": {"type": "string", "description": "Source molecule SMILES to edit"},
            "replace": {"type": "string", "default": "hydroxyl",
                        "description": "Name of the functional group to remove (hydroxyl/alcohol, amine, thiol, "
                                       "carboxyl, aldehyde, nitro, halogen, etc.). Default = alcohol -OH"},
            "to": {"type": "string",
                   "description": "Name of the functional group to attach (amine/thiol/fluoro/chloro/bromo/iodo/methoxy/"
                                  "cyano/carboxyl/methyl/hydrogen, etc.) or a fragment SMILES. "
                                  "If omitted, randomly picks several representative substituents and returns them (varies per call)."},
            "replace_smarts": {"type": "string",
                               "description": "Directly specify the substructure to remove as SMARTS, instead of replace"},
        },
        "required": ["smiles"],
    },
)
def transform_molecule(smiles, replace="hydroxyl", to=None, replace_smarts=None):
    return transform.substitute_group(smiles, replace=replace, to=to,
                                      replace_smarts=replace_smarts)
