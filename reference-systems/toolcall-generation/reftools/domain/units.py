"""Unit conversion, owned by the harness and performed deterministically.

A question may give a value in K, degrees F, kPa, g/L or Da, while the database column has
one fixed unit (bp and mp in degrees C, ct in K, mw in g/mol, vp in atm, ds in g/cm3, and so
on). Arithmetic done by the model is a silent-error risk, so conversion is code.

Covered quantities: temperature, pressure, density, molar mass, molar energy, molar heat
capacity, area, molecular volume, molar volume, concentration, wavelength and molar
absorptivity. Matching ignores case, so for pairs that differ only in case - uM against um,
nM against nm - only one member is registered, to keep the two apart.

This module knows nothing about properties. properties.py holds each property's database
unit and search.py connects the two.
"""

from __future__ import annotations

_ALIASES = {
    "c": "C", "°c": "C", "degc": "C", "celsius": "C", "섭씨": "C", "도씨": "C", "도": "C",
    "k": "K", "kelvin": "K", "켈빈": "K",
    "f": "F", "°f": "F", "degf": "F", "fahrenheit": "F", "화씨": "F",
    "atm": "atm",
    "kpa": "kPa", "pa": "Pa", "mpa": "MPa", "bar": "bar",
    "mmhg": "mmHg", "torr": "mmHg", "psi": "psi",
    "g/cm3": "g/cm3", "g/cm^3": "g/cm3", "g/ml": "g/cm3", "g/cc": "g/cm3",
    "g/l": "g/L", "kg/m3": "g/L", "kg/m^3": "g/L", "kg/l": "kg/L",
    "g/mol": "g/mol", "da": "g/mol", "dalton": "g/mol", "amu": "g/mol",
    "kda": "kDa", "kilodalton": "kDa",
    "kj/mol": "kJ/mol", "kilojoule/mol": "kJ/mol", "kilojoules/mol": "kJ/mol",
    "kcal/mol": "kcal/mol", "kilocalorie/mol": "kcal/mol", "kilocalories/mol": "kcal/mol",
    "cal/mol": "cal/mol", "calorie/mol": "cal/mol", "calories/mol": "cal/mol",
    "j/mol": "J/mol", "joule/mol": "J/mol", "joules/mol": "J/mol",
    "ev": "eV", "electronvolt": "eV", "electronvolts": "eV", "electron volt": "eV",
    "hartree": "Hartree", "eh": "Hartree",
    "cal/(k*mol)": "cal/(K*mol)", "cal/(mol*k)": "cal/(K*mol)",
    "cal/(k mol)": "cal/(K*mol)", "cal/(mol k)": "cal/(K*mol)", "cal/mol/k": "cal/(K*mol)",
    "j/(k*mol)": "J/(K*mol)", "j/(mol*k)": "J/(K*mol)",
    "j/(k mol)": "J/(K*mol)", "j/(mol k)": "J/(K*mol)", "j/mol/k": "J/(K*mol)",
    "a^2": "A^2", "å^2": "A^2", "a2": "A^2", "å²": "A^2", "angstrom^2": "A^2", "angstrom2": "A^2",
    "nm^2": "nm^2", "nm2": "nm^2",
    "a^3": "A^3", "å^3": "A^3", "a3": "A^3", "å³": "A^3", "angstrom^3": "A^3", "angstrom3": "A^3",
    "nm^3": "nm^3", "nm3": "nm^3",
    "cm^3/mol": "cm^3/mol", "cm3/mol": "cm^3/mol", "ml/mol": "mL/mol",
    "l/mol": "L/mol", "m^3/mol": "m^3/mol", "m3/mol": "m^3/mol",
    "mol/l": "mol/L",
    "mm": "mM", "mmol/l": "mM", "millimolar": "mM",
    "um": "uM", "µm": "uM", "micromolar": "uM",
    "a": "A", "å": "A", "angstrom": "A", "angstroms": "A",
    "l/(mol*cm)": "L/(mol*cm)", "l/(mol cm)": "L/(mol*cm)", "l*mol^-1*cm^-1": "L/(mol*cm)",
    "m^-1 cm^-1": "L/(mol*cm)", "m-1cm-1": "L/(mol*cm)", "m-1 cm-1": "L/(mol*cm)",
    "l mol-1 cm-1": "L/(mol*cm)", "l.mol-1.cm-1": "L/(mol*cm)",
}

_QUANTITY = {
    "C": "temperature", "K": "temperature", "F": "temperature",
    "atm": "pressure", "kPa": "pressure", "Pa": "pressure", "MPa": "pressure",
    "bar": "pressure", "mmHg": "pressure", "psi": "pressure",
    "g/cm3": "density", "g/L": "density", "kg/L": "density",
    "g/mol": "molar_mass", "kDa": "molar_mass",
    "kJ/mol": "molar_energy", "kcal/mol": "molar_energy", "cal/mol": "molar_energy",
    "J/mol": "molar_energy", "eV": "molar_energy", "Hartree": "molar_energy",
    "cal/(K*mol)": "molar_heat_capacity", "J/(K*mol)": "molar_heat_capacity",
    "A^2": "area", "nm^2": "area",
    "A^3": "molecular_volume", "nm^3": "molecular_volume",
    "cm^3/mol": "molar_volume", "mL/mol": "molar_volume",
    "L/mol": "molar_volume", "m^3/mol": "molar_volume",
    "M": "concentration", "mol/L": "concentration", "mM": "concentration", "uM": "concentration",
    "nm": "wavelength", "A": "wavelength",
    "L/(mol*cm)": "molar_absorptivity",
}

# canonical: temperature=C, pressure=atm, density=g/cm3, molar_mass=g/mol,
#            molar_energy=kJ/mol, molar_heat_capacity=J/(K*mol), area=A^2,
#            molecular_volume=A^3, molar_volume=cm^3/mol, concentration=M(mol/L),
#            wavelength=nm, molar_absorptivity=L/(mol*cm)
_TO_CANON = {
    "C": (1.0, 0.0),
    "K": (1.0, -273.15),
    "F": (5.0 / 9.0, -32.0 * 5.0 / 9.0),
    "atm": (1.0, 0.0),
    "kPa": (1.0 / 101.325, 0.0),
    "Pa": (1.0 / 101_325.0, 0.0),
    "MPa": (1000.0 / 101.325, 0.0),
    "bar": (1.0 / 1.01325, 0.0),
    "mmHg": (1.0 / 760.0, 0.0),
    "psi": (1.0 / 14.6959, 0.0),
    "g/cm3": (1.0, 0.0),
    "g/L": (1.0 / 1000.0, 0.0),
    "kg/L": (1.0, 0.0),
    "g/mol": (1.0, 0.0),
    "kDa": (1000.0, 0.0),
    "kJ/mol": (1.0, 0.0),
    "kcal/mol": (4.184, 0.0),
    "cal/mol": (0.004184, 0.0),
    "J/mol": (0.001, 0.0),
    "eV": (96.485332, 0.0),
    "Hartree": (2625.4996, 0.0),
    # 1 cal = 4.184 J
    "J/(K*mol)": (1.0, 0.0),
    "cal/(K*mol)": (4.184, 0.0),
    "A^2": (1.0, 0.0),
    "nm^2": (100.0, 0.0),
    "A^3": (1.0, 0.0),
    "nm^3": (1000.0, 0.0),
    # 1 mL = 1 cm^3, 1 L = 1000 cm^3, 1 m^3 = 10^6 cm^3
    "cm^3/mol": (1.0, 0.0),
    "mL/mol": (1.0, 0.0),
    "L/mol": (1000.0, 0.0),
    "m^3/mol": (1_000_000.0, 0.0),
    "M": (1.0, 0.0),
    "mol/L": (1.0, 0.0),
    "mM": (0.001, 0.0),
    "uM": (0.000001, 0.0),
    # 1 Å = 0.1 nm
    "nm": (1.0, 0.0),
    "A": (0.1, 0.0),
    "L/(mol*cm)": (1.0, 0.0),
}

CANONICAL = {"temperature": "C", "pressure": "atm",
             "density": "g/cm3", "molar_mass": "g/mol",
             "molar_energy": "kJ/mol", "molar_heat_capacity": "J/(K*mol)",
             "area": "A^2", "molecular_volume": "A^3", "molar_volume": "cm^3/mol",
             "concentration": "M", "wavelength": "nm", "molar_absorptivity": "L/(mol*cm)"}


class UnitError(ValueError):
    pass


def normalize_unit(unit: str | None) -> str | None:
    if unit is None:
        return None
    u = unit.strip()
    return _ALIASES.get(u.lower(), u)


def quantity_of(unit: str) -> str | None:
    return _QUANTITY.get(normalize_unit(unit) or "")


def _to_canonical(value: float, unit: str) -> float:
    f, off = _TO_CANON[unit]
    return f * value + off


def _from_canonical(value: float, unit: str) -> float:
    f, off = _TO_CANON[unit]
    return (value - off) / f


def convert(value: float, from_unit: str, to_unit: str) -> float:
    """Convert value from from_unit to to_unit. Both must measure the same quantity."""
    fu, tu = normalize_unit(from_unit), normalize_unit(to_unit)
    if fu is None or tu is None:
        raise UnitError(f"unknown unit: from={from_unit!r}, to={to_unit!r}")
    if fu == tu:
        return float(value)
    qf, qt = _QUANTITY.get(fu), _QUANTITY.get(tu)
    if qf is None or qt is None:
        raise UnitError(f"unsupported unit: from={fu!r}, to={tu!r}")
    if qf != qt:
        raise UnitError(f"different physical quantities: {fu}({qf}) -> {tu}({qt})")
    return _from_canonical(_to_canonical(float(value), fu), tu)


def convert_delta(value: float, from_unit: str, to_unit: str) -> float:
    """Convert a difference - a width or an uncertainty such as a *_std column - rather than an
absolute value.

Under an affine conversion canonical = factor * v + offset, the offset cancels for a
difference, so only the factor applies: a standard deviation of 5 degrees C is 5 K, and 5
degrees F is 5 * (5/9) degrees C. Converting such a value as if it were absolute would add
273.15 and give a wrong answer without any error.
    """
    fu, tu = normalize_unit(from_unit), normalize_unit(to_unit)
    if fu is None or tu is None:
        raise UnitError(f"unknown unit: from={from_unit!r}, to={to_unit!r}")
    if fu == tu:
        return float(value)
    qf, qt = _QUANTITY.get(fu), _QUANTITY.get(tu)
    if qf is None or qt is None or qf != qt:
        raise UnitError(f"delta conversion not possible: {fu!r} -> {tu!r}")
    return float(value) * (_TO_CANON[fu][0] / _TO_CANON[tu][0])


def convert_to(value: float, from_unit: str, db_unit: str) -> dict:
    """Convert, and return the result together with a description of what was done."""
    converted = convert(value, from_unit, db_unit)
    return {
        "input": value, "from_unit": normalize_unit(from_unit),
        "db_unit": normalize_unit(db_unit), "value": converted,
        "changed": normalize_unit(from_unit) != normalize_unit(db_unit),
    }
