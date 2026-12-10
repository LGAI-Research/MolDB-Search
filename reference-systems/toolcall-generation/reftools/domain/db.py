"""Database connection and a read-only execution guard (a harness-level safeguard).

Instead of relying on a separate read-only database account, the harness itself allows only
SELECT. The defense has two layers:
  (1) SQL string guard : only a single SELECT/WITH statement passes; DDL/DML keywords are blocked
  (2) session read-only: default_transaction_read_only=on makes the database reject any write

Every query carries a statement_timeout, and the caller must supply a LIMIT.

The database holds roughly 110 million rows, so a full scan is out of the question. Shaping
queries so that an index is used is search.py's responsibility; this module only executes them
safely.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import psycopg


def _find_repo_root() -> Path:
    here = Path(__file__).resolve()
    for p in here.parents:
        if (p / "config").is_dir():
            return p
    return here.parents[3]


_REPO_ROOT = _find_repo_root()
_DEFAULT_CONFIG = _REPO_ROOT / "config" / "postgresql_connect_config.json"

_SEARCH_PATH_OK = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\s*,\s*[A-Za-z_][A-Za-z0-9_]*)*")

DEFAULT_TIMEOUT_MS = 30_000
DEFAULT_MAX_ROWS = 1_000


def load_db_config(config_path: str | Path | None = None) -> dict:
    """Load the connection settings (JSON).

    Precedence: the config_path argument, then the MOLDB_CONFIG environment variable, then
    config/ at the repository root.
    """
    if config_path is None:
        config_path = os.environ.get("MOLDB_CONFIG") or None
    path = Path(config_path) if config_path else _DEFAULT_CONFIG
    if not path.exists():
        raise FileNotFoundError(
            f"DB config file not found: {path}\n"
            f"Create one using config/postgresql_connect_config.example.json as a template."
        )
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def get_connection(config_path: str | Path | None = None,
                   timeout_ms: int = DEFAULT_TIMEOUT_MS) -> "psycopg.Connection":
    """Return an autocommit connection pinned to read-only.

    default_transaction_read_only is set at the session level, so even if write SQL slipped past
    the string guard, the database would still refuse it.
    """
    cfg = load_db_config(config_path)
    conn = psycopg.connect(
        host=cfg["host"], port=cfg["port"], dbname=cfg["dbname"],
        user=cfg["user"], password=cfg["password"],
        connect_timeout=20, autocommit=True,
        client_encoding="UTF8",
    )
    with conn.cursor() as cur:
        cur.execute("SET default_transaction_read_only = on;")
        cur.execute(f"SET statement_timeout = {int(timeout_ms)};")
        sp = cfg.get("search_path")
        if sp:
            if not _SEARCH_PATH_OK.fullmatch(str(sp)):
                raise ValueError(f"Malformed search_path: {sp!r}")
            cur.execute(f"SET search_path = {sp};")
    return conn


_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|"
    r"copy|merge|call|do|vacuum|analyze|reindex|refresh|comment|"
    r"set|reset|begin|commit|rollback|savepoint|listen|notify|"
    r"prepare|execute|declare|fetch|lock|cluster|import)\b",
    re.IGNORECASE,
)


def _strip_sql_comments(sql: str) -> str:
    """Strip -- line comments and /* */ block comments so they cannot be used to slip past the guard."""
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    sql = re.sub(r"--[^\n]*", " ", sql)
    return sql


def assert_read_only_select(sql: str) -> None:
    """Raise ValueError unless the SQL is a single read-only SELECT/WITH statement."""
    if not sql or not sql.strip():
        raise ValueError("empty SQL.")

    cleaned = _strip_sql_comments(sql).strip().rstrip(";").strip()

    if ";" in re.sub(r"'(?:[^']|'')*'", "", cleaned):
        raise ValueError("multiple statements are not allowed (semicolon found).")

    head = cleaned.lstrip("( ").lower()
    if not (head.startswith("select") or head.startswith("with")):
        raise ValueError("only read queries starting with SELECT or WITH are allowed.")

    literal_free = re.sub(r"'(?:[^']|'')*'", "''", cleaned)
    m = _FORBIDDEN.search(literal_free)
    if m:
        raise ValueError(f"disallowed keyword found: {m.group(0)}")


def run_select(sql: str,
               params: list | tuple | None = None,
               conn: "psycopg.Connection | None" = None,
               config_path: str | Path | None = None,
               timeout_ms: int = DEFAULT_TIMEOUT_MS,
               max_rows: int = DEFAULT_MAX_ROWS) -> dict[str, Any]:
    """Execute a read-only SELECT safely and return the result as a dict.

    Returns {columns, rows, rowcount, truncated, sql, params}, where rows is a list[list] holding
    at most max_rows entries and truncated reports whether the result was cut at that limit.
    The caller must include a LIMIT in the SQL; max_rows is the harness's second line of defense.
    """
    assert_read_only_select(sql)

    own_conn = conn is None
    if own_conn:
        conn = get_connection(config_path=config_path, timeout_ms=timeout_ms)
    try:
        with conn.cursor() as cur:
            cur.execute(f"SET statement_timeout = {int(timeout_ms)};")
            cur.execute(sql, params or None)
            columns = [d.name for d in cur.description] if cur.description else []
            fetched = cur.fetchmany(max_rows + 1)
            truncated = len(fetched) > max_rows
            rows = [list(r) for r in fetched[:max_rows]]
        return {
            "columns": columns,
            "rows": rows,
            "rowcount": len(rows),
            "truncated": truncated,
            "sql": sql,
            "params": list(params) if params else [],
        }
    finally:
        if own_conn:
            conn.close()
