"""The tool surface exposed to the model: a registry plus the individual tools.

Importing this package registers every tool through its decorator.
Public API: tool, tool_specs, run_tool, TOOLS.
"""

from __future__ import annotations

from .registry import TOOLS, run_tool, tool, tool_specs

from . import search_tool          # noqa: E402,F401  search_molecules
from . import aggregate_tool
from . import naming_tool          # noqa: E402,F401  resolve_molecule_name
from . import lookup_tool
from . import structure_tool       # noqa: E402,F401  build_substructure_query, verify_smarts
from . import transform_tool
from . import property_tool        # noqa: E402,F401  get_property_info
from . import units_tool           # noqa: E402,F401  convert_units
from . import derive_tool

__all__ = ["TOOLS", "tool", "tool_specs", "run_tool"]
