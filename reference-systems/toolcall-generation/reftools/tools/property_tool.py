"""get_property_info -- which properties are supported, in what units, with what distribution."""

from __future__ import annotations

from ..domain import prediction_model, properties
from .registry import tool


@tool(
    name="get_property_info",
    description=("Look up the list of supported properties/units, or the distribution statistics (min/max/median, etc.) of a specific property. "
                 "Given a specific property, returns whether it is supported, its DB unit, and its distribution (whether a value is an outlier = a hint about prediction reliability). "
                 "For unsupported properties (e.g. viscosity/kinematic viscosity/refractive index) it says so."
                 "\nStatus values this tool can return. With property omitted the result has NO 'status' - it is just the supported list. With a property given: 'ok' = the property is stored in this DB and its statistics are included; 'derived' = not stored, but computed from other properties (the result gives the formula and its base properties); 'unsupported' = that property is not stored in this DB. This one value covers both a property that exists as a concept but is not here AND a name that matched nothing at all, because from your side the fact is the same: you cannot get that value from this DB. When the name matched nothing, the result also carries a 'hint' naming the closest known properties - use it to fix the name and ask again before concluding the property is absent."),
    input_schema={
        "type": "object",
        "properties": {
            "property": {"type": "string",
                         "description": "Property name/code. Omit to return the full supported list."},
        },
    },
)
def get_property_info(property=None):
    if not property:
        return {"supported": properties.list_supported(),
                "derived": properties.list_derived(),
                "note": f"All values are {prediction_model.prediction_model_name()} predictions. "
                        "computed (mw/counts, etc.) have no *_std; predicted ones have *_std. "
                        "derived (derived properties) are computed from base properties (bulk search filtering to be extended). "
                        "viscosity (cP)/refractive index/surface tension/autoignition temperature, etc. are not in the DB (unsupported)."}
    r = properties.resolve_property(property)
    if r["status"] != "ok":
        return r
    stats = properties.get_statistics(r["code"])
    return {"status": "ok", "code": r["code"], "name": r["name"], "db_unit": r["db_unit"],
            "category": properties.category(r["code"]), "has_std": properties.has_std(r["code"]),
            "statistics": stats,
            "note": "If a value is extreme relative to statistics' min/max/median, prediction reliability may be low."}
