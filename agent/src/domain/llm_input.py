"""Input-side setting: how much of a tool_result the model is shown.

max_smiles_rows is the number of leading rows that keep their SMILES when a tool_result is
turned into model input. Beyond that only id and properties are kept, which saves tokens;
the harness still holds the complete result.

Whether SMILES are injected into the *final answer* is a different question, handled in
answer_smiles.py.
"""

from __future__ import annotations

from . import appconfig

_DEFAULT_MAX_SMILES_ROWS = 20


def max_smiles_rows() -> int:
    """How many leading rows keep their SMILES in model input. Invalid settings fall back to the
default, and a negative value is treated as zero.
    """
    try:
        n = int(appconfig.get("llm_input", "max_smiles_rows", _DEFAULT_MAX_SMILES_ROWS))
    except (TypeError, ValueError):
        return _DEFAULT_MAX_SMILES_ROWS
    return max(0, n)
