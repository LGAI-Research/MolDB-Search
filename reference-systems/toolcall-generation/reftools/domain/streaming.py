"""Batched streaming execution -- results arrive a piece at a time, under a budget.

A server-side cursor (`DECLARE ... FETCH`) is used rather than keyset pagination. Keyset
pagination forces id order, which means collecting every match and sorting it whenever a search
condition rides its own index and emits rows in that index's order. A cursor forces no ordering,
so the query keeps its own plan and the result comes back a little at a time.

`statement_timeout` applies to each FETCH separately, so the batch size decides how far apart the
possible stopping points are: when a condition is rare, filling one large batch means scanning a
long way and that single FETCH can time out as a whole. Batches therefore start small and grow.

`db.get_connection()` runs in autocommit, where `DECLARE CURSOR` is rejected
(`NoActiveSqlTransaction`), so the work here is wrapped in an explicit transaction. The session is
read-only, so opening one still does not make writes possible.
"""

from __future__ import annotations

import itertools
import time
from typing import Any, Iterator

import psycopg

from . import db

_CURSOR_SEQ = itertools.count(1)

def _cursor_name() -> str:
    return f"agent_stream_{next(_CURSOR_SEQ)}"


class Budget:
    """Stopping conditions for streaming. The first one to run out stops the scan, and the reason is kept.

    A None value means that axis is unlimited (the exhaustive profile). An unlimited budget means
    searching until everything satisfying the conditions has been found, which is the behaviour on a
    small database. The difference between the modes is therefore nothing but the values in this object.
    """

    def __init__(self, *, target: int | None = None, scan_rows: int | None = None,
                 time_ms: int | None = None, page_size: int = 2000,
                 first_page_size: int = 200, stmt_timeout_ms: int | None = None):
        self.target = target
        self.scan_rows = scan_rows
        self.time_ms = time_ms
        self.page_size = max(1, int(page_size))
        self.first_page_size = max(1, min(int(first_page_size), self.page_size))
        self.stmt_timeout_ms = stmt_timeout_ms
        self._t0 = time.monotonic()

    def start(self) -> None:
        self._t0 = time.monotonic()

    @property
    def elapsed_ms(self) -> float:
        return (time.monotonic() - self._t0) * 1000.0

    def exceeded(self, *, matched: int, scanned: int) -> str | None:
        """The stop_reason of whichever budget is spent; None while there is still headroom."""
        if self.target is not None and matched >= self.target:
            return "target_reached"
        if self.scan_rows is not None and scanned >= self.scan_rows:
            return "scan_budget"
        if self.time_ms is not None and self.elapsed_ms >= self.time_ms:
            return "time_budget"
        return None


def iter_batches(conn: "psycopg.Connection", sql: str, params: list | None,
                 budget: "Budget", state: dict, next_size=None
                 ) -> Iterator[tuple[list[str], list[list]]]:
    """Yield (columns, rows) batches in order through a server-side cursor.

    The batch starts small and doubles on every success (first_page_size -> page_size). Asking for a lot
    at once means that, when the condition is rare, that one FETCH hits statement_timeout as a whole and
    nothing at all is salvaged -- a two-anchor ester+hydroxyl query can answer
    FETCH 5 immediately while FETCH 2000 timed out after 25 seconds. A timeout kills the transaction, so
    "try again smaller" is not available (the cursor is gone); starting small is the only safe strategy.

    When a FETCH does time out, iteration ends without raising an exception, but state["cut"] is set to
    True to signal that the result was cut short. Without that signal the caller takes the result for
    exhausted and reports a partial result as the whole.
    """
    db.assert_read_only_select(sql)
    want = budget.first_page_size

    def _arm_timeout(cur) -> None:
        """Set the time allowed for this FETCH.

        This solves two problems at once: it overrides a lower session timeout left behind by an earlier
        short query on the same connection (the five-second size estimate, for instance), and it stops a
        single FETCH from outlasting the remaining time budget. The budget can only be checked once a batch
        is finished, so one long FETCH overshoots it badly (tens of seconds against a 20-second
        budget). Capping each FETCH at the time that is left prevents that overshoot.
        """
        ms = budget.stmt_timeout_ms
        if budget.time_ms is not None:
            remaining = int(budget.time_ms - budget.elapsed_ms)
            ms = remaining if ms is None else min(ms, remaining)
        if ms is not None:
            cur.execute(f"SET statement_timeout = {max(500, int(ms))};")

    with conn.transaction():
        with conn.cursor(name=_cursor_name()) as cur:
            cur.itersize = want
            with conn.cursor() as _c:
                _arm_timeout(_c)
            cur.execute(sql, params or None)
            columns = [d.name for d in cur.description] if cur.description else []
            while True:
                n = want if next_size is None else max(1, min(want, next_size()))
                _t0 = time.monotonic()
                try:
                    with conn.cursor() as _c:
                        _arm_timeout(_c)
                    chunk = cur.fetchmany(n)
                except psycopg.errors.QueryCanceled:
                    state["cut"] = True
                    return
                if not chunk:
                    return
                yield columns, [list(r) for r in chunk]
                if len(chunk) < n:
                    return
                _spent = time.monotonic() - _t0
                _cap_s = (budget.stmt_timeout_ms or 0) / 1000.0
                if _cap_s > 0 and _spent > _cap_s * 0.5:
                    want = max(budget.first_page_size, want // 2)
                elif _cap_s <= 0 or _spent < _cap_s * 0.25:
                    want = min(want * 2, budget.page_size)


def run(conn: "psycopg.Connection", sql: str, params: list | None, budget: Budget,
        *, keep: Any = None, drops: bool = True, on_batch: Any = None) -> dict[str, Any]:
    """Stream the scan and collect the rows that pass the conditions.

    keep(rows) -> the list of rows that pass. None means every row passes (a search with no
                  post-processing).
    drops       : whether keep can actually remove rows. When it is False (an annotation column that
                  only adds a value, say), rows fetched equals rows returned, which allows fetching no
                  more than are needed.
    on_batch(columns, kept, matched, scanned) : an optional callback invoked once per batch. It is the
                  channel for emitting results as they are found rather than waiting for the whole set:
                  the caller (Chat) uses it to show progress, and rows found so far are not lost if an
                  exception interrupts the scan.

    Returns {columns, rows, scanned, stop_reason, has_more}
      - stop_reason : exhausted | target_reached | scan_budget | time_budget
      - has_more    : whether the scan stopped without being exhausted (more may remain)
    """
    budget.start()
    columns: list[str] = []
    kept_all: list[list] = []
    scanned = 0
    stop_reason = "exhausted"
    exhausted = True

    adaptive = (keep is None or not drops) and budget.target is not None
    state: dict = {"cut": False}

    def _next_size() -> int:
        return budget.target - len(kept_all) + 1

    for cols, rows in iter_batches(conn, sql, params, budget, state,
                                   next_size=_next_size if adaptive else None):
        if not columns:
            columns = cols
        scanned += len(rows)
        kept = list(rows) if keep is None else keep(rows)
        kept_all.extend(kept)
        if on_batch is not None:
            over = 0 if budget.target is None else max(0, len(kept_all) - budget.target)
            try:
                on_batch(columns, kept[:max(0, len(kept) - over)] if over else kept,
                         len(kept_all) - over, scanned)
            except Exception:
                pass
        hit = budget.exceeded(matched=len(kept_all), scanned=scanned)
        if hit:
            stop_reason, exhausted = hit, False
            break
    else:
        if state["cut"]:
            stop_reason, exhausted = "time_budget", False
        elif budget.time_ms is not None and budget.elapsed_ms >= budget.time_ms:
            stop_reason, exhausted = "time_budget", False

    if budget.target is not None and len(kept_all) > budget.target:
        kept_all = kept_all[:budget.target]
        stop_reason, exhausted = "target_reached", False

    return {"columns": columns, "rows": kept_all, "scanned": scanned,
            "stop_reason": stop_reason, "has_more": not exhausted}
