"""Name of the property-prediction model (model.prediction_model in config/agent_config.yaml).

Every property value in the database is the output of a prediction model. The name and version
are read from the configuration rather than hard-coded, and are reported in the answer caveat so
a reader knows the values are predictions. The agent version is identified by its folder name.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from . import appconfig

# domain/prediction_model.py -> src -> version root
_VERSION = Path(__file__).resolve().parents[2].name

_FALLBACK = "prediction model"


@lru_cache(maxsize=None)
def prediction_model_name(version: str | None = None) -> str:
    """Prediction-model name for the given version (default: the current one).

    Config shape: model.prediction_model = {"default": ..., "by_version": {version: name}}.
    """
    version = version or _VERSION
    pm = appconfig.get("model", "prediction_model", None) or {}
    if not isinstance(pm, dict):
        return _FALLBACK
    by = pm.get("by_version") or {}
    return by.get(version) or pm.get("default") or _FALLBACK
