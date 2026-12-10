"""convert_units -- unit conversion."""

from __future__ import annotations

from ..domain import units
from .registry import tool


@tool(
    name="convert_units",
    description=("Convert units (temperature C/K/F, pressure atm/kPa/Pa/bar/mmHg/psi, density g/cm3·g/L·kg/L, mass g/mol=Da). "
                 "search_molecules converts automatically internally so this is usually not needed, but it can be used to check/explain values."
                 "\nStatus values this tool can return. 'ok': the value was converted. 'error': the two units are not convertible into each other, or one of them is not recognized."),
    input_schema={
        "type": "object",
        "properties": {
            "value": {"type": "number"},
            "from_unit": {"type": "string"},
            "to_unit": {"type": "string"},
        },
        "required": ["value", "from_unit", "to_unit"],
    },
)
def convert_units(value, from_unit, to_unit):
    try:
        return {"status": "ok", "value": units.convert(value, from_unit, to_unit),
                "from_unit": units.normalize_unit(from_unit),
                "to_unit": units.normalize_unit(to_unit)}
    except units.UnitError as e:
        return {"status": "error", "error": str(e)}
