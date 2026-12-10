"""Output-side setting: whether the harness injects SMILES into the final answer.

When enabled, the harness fills the SMILES column of the answer's markdown table by
matching on the id column. Rows whose id is not found are left alone rather than being
forced to match.

How many SMILES rows are put into the *model's input* is a different question, handled in
llm_input.py.
"""

from __future__ import annotations

from . import appconfig

_DEFAULT_INJECT_SMILES = True
_DEFAULT_APPLIED_CONDITIONS = True


def inject_smiles() -> bool:
    """Whether SMILES are injected into the answer table; defaults to true for an invalid setting."""
    val = appconfig.get("answer", "inject_smiles", _DEFAULT_INJECT_SMILES)
    return bool(val) if isinstance(val, bool) else _DEFAULT_INJECT_SMILES


def applied_conditions() -> bool:
    """Whether the harness appends the conditions that were actually executed to the answer.

As with SMILES injection, the harness states the executed conditions beside the model's prose
so a reader can tell the two apart.
    """
    val = appconfig.get("answer", "applied_conditions", _DEFAULT_APPLIED_CONDITIONS)
    return bool(val) if isinstance(val, bool) else _DEFAULT_APPLIED_CONDITIONS
