"""Scale profile: how large the target database is decides when a search may stop.

The same agent answers questions against a ten-thousand-row database and against a
hundred-million-row one. Rather than two code paths, there is one path and two budgets.

    exhaustive  unlimited budget - every molecule that matches is found.
    bounded     limited budget - the search stops when the budget is spent and says so in
                the completeness contract it returns.

`scale.mode` in config/agent_config.yaml picks the profile. Under the default, auto, the
estimated row count of the target database is read once per session and compared with
`scale.auto_threshold_rows`. The estimate comes from the planner's statistics rather than an
exact COUNT(*), because on a large table the exact count is itself slow enough to time out.

This module knows nothing about which database it is looking at - only how many rows it has.
"""

from __future__ import annotations

import os
from typing import Any

from . import appconfig

EXHAUSTIVE = "exhaustive"
BOUNDED = "bounded"

_DEFAULTS: dict[str, Any] = {
    "mode": "auto",
    "auto_threshold_rows": 1_000_000,
    "bounded": {"target_matches": 1000, "scan_budget_rows": 200_000,
                "time_budget_ms": 20_000, "page_size": 2000},
    "exhaustive": {"max_rows": 100_000},
}

_ROWS_MEMO: dict[str, int | None] = {}


def _cfg(key: str):
    return appconfig.get("scale", key, _DEFAULTS[key])


def _budget_cfg(profile: str) -> dict:
    node = _cfg(profile)
    base = dict(_DEFAULTS[profile])
    if isinstance(node, dict):
        base.update(node)
    return base


def _memo_key(config_path) -> str:
    return str(config_path) if config_path else (os.environ.get("MOLDB_CONFIG") or "<default>")


def estimated_rows(config_path=None, conn=None) -> int | None:
    """Estimated row count of the target database's molecules table, or None if unknown.

Reads the planner's statistics (pg_class.reltuples): not exact, but immediate. A table that
has never been analysed reports -1 or 0, which is returned as None rather than as a count.
    """
    key = _memo_key(config_path)
    if key in _ROWS_MEMO:
        return _ROWS_MEMO[key]
    rows = None
    try:
        from . import db as _db
        out = _db.run_select(
            """SELECT CASE WHEN c.relkind = 'p' OR c.reltuples <= 0 THEN (
                        SELECT COALESCE(SUM(ch.reltuples), 0)::bigint
                        FROM pg_inherits i JOIN pg_class ch ON ch.oid = i.inhrelid
                        WHERE i.inhparent = c.oid AND ch.reltuples > 0)
                      ELSE c.reltuples::bigint END
               FROM pg_class c WHERE c.oid = 'molecules'::regclass""",
            conn=conn, config_path=config_path, max_rows=1, timeout_ms=5_000)
        if out["rows"]:
            n = out["rows"][0][0]
            if n is not None and int(n) > 0:
                rows = int(n)
    except Exception:
        rows = None
    _ROWS_MEMO[key] = rows
    return rows


def resolve(config_path=None, conn=None) -> dict[str, Any]:
    """Resolve the active scale profile and its budget.

Returns {profile, mode, detected, estimated_rows, threshold, budget}, where `detected` says
whether auto mode actually measured the size (False means the profile came from the
fallback), and `budget` holds that profile's limits (for bounded: target_matches,
scan_budget_rows and the rest).
    """
    mode = str(_cfg("mode") or "auto").strip().lower()
    threshold = int(_cfg("auto_threshold_rows") or _DEFAULTS["auto_threshold_rows"])

    if mode in (EXHAUSTIVE, BOUNDED):
        profile, detected, rows = mode, True, None
    else:
        if mode != "auto":
            mode = "auto"
        rows = estimated_rows(config_path=config_path, conn=conn)
        if rows is None:
            profile, detected = EXHAUSTIVE, False
        else:
            profile, detected = (EXHAUSTIVE if rows <= threshold else BOUNDED), True

    return {"profile": profile, "mode": mode, "detected": detected,
            "estimated_rows": rows, "threshold": threshold,
            "budget": _budget_cfg(profile)}


def profile(config_path=None, conn=None) -> str:
    """Name of the active profile: "exhaustive" or "bounded"."""
    return resolve(config_path=config_path, conn=conn)["profile"]


def is_bounded(config_path=None, conn=None) -> bool:
    return profile(config_path=config_path, conn=conn) == BOUNDED


def summary(config_path=None, conn=None) -> str:
    """One-line summary of the active profile, for diagnostic output."""
    r = resolve(config_path=config_path, conn=conn)
    if r["mode"] == "auto":
        rows = f"{r['estimated_rows']:,}" if r["estimated_rows"] is not None else "unknown"
        how = f"auto: ~{rows} rows vs threshold {r['threshold']:,}"
        if not r["detected"]:
            how += " (not detected -> fell back)"
    else:
        how = f"pinned by config ({r['mode']})"
    return f"{r['profile']} ({how})"


def reset_cache() -> None:
    """Forget the cached row estimate, so the next call measures again.

Needed after the target database changes within one process.
    """
    _ROWS_MEMO.clear()
