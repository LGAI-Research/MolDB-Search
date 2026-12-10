"""Access helper for the unified configuration file (config/agent_config.yaml).

All settings live in one YAML grouped into sections. A value sits directly under its key, and
its meaning and allowed options are documented in the comment right above it; the code reads
only the value.

A single get(section, key, default) serves every domain loader (cuda / prediction_model /
llm_input / answer). If the file is missing or unreadable, the caller's default is returned, so
each loader keeps working without it.

Database credentials are not kept here -- db.py reads them separately from a file that is not
tracked in version control.
"""

from __future__ import annotations

from pathlib import Path

import yaml

_FILENAME = "agent_config.yaml"


def _config_path() -> Path:
    """Locate config/agent_config.yaml by walking up from this file.

    If it is not found, a best-guess repository-root path is returned; read() then fails and
    each caller falls back to its own default."""
    here = Path(__file__).resolve()
    for p in here.parents:
        cfg = p / "config" / _FILENAME
        if cfg.exists():
            return cfg
    return here.parents[3] / "config" / _FILENAME


def _load() -> dict:
    """Read the whole configuration as a dict; an empty dict on failure.

    Re-read on every call (the file is small), so edits take effect without a restart."""
    try:
        data = yaml.safe_load(_config_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def path() -> str:
    """Path of the configuration file in use, or the best-guess path if absent."""
    return str(_config_path())


def get(section: str, key: str, default=None):
    """Return [section][key] from agent_config.yaml, or default if absent.

    A value sits directly under its key (cuda_devices: [0,1,2,3]). A {value: ...} wrapper is
    also unwrapped. null (None) counts as set and is returned as is.
    """
    node = _load().get(section)
    if not isinstance(node, dict):
        return default
    if key not in node:
        return default
    leaf = node[key]
    if isinstance(leaf, dict) and "value" in leaf:
        return leaf["value"]
    return leaf
