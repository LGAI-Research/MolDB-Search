"""Result-list display format (answer.result_list_format in config/agent_config.yaml).

How the harness renders a result list (random | columns | table | blocks) is read from the
configuration rather than hard-coded. Chat(result_format=...) overrides it per call.
"""

from __future__ import annotations

from . import appconfig

VALID = ("random", "columns", "table", "blocks")
_DEFAULT = "random"


def result_list_format() -> str:
    """The configured answer.result_list_format, lower-cased. 'random' if missing or invalid."""
    val = str(appconfig.get("answer", "result_list_format", _DEFAULT) or _DEFAULT).strip().lower()
    return val if val in VALID else _DEFAULT
