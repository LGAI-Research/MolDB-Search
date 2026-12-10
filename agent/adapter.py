"""Benchmark adapter for the agent (system iv).

The harness finds this class through `agent.adapter: "<path to this file>:AgentLoopAdapter"`,
since the adapter resolver accepts a file path, which is why the binding lives beside the agent
it drives rather than inside the benchmark folder.

This adapter runs inside the harness interpreter, so that interpreter must satisfy the agent's
own dependencies (`setup_env.sh` builds a suitable environment). The model is loaded once per
worker in `setup`, not once per question.

Results reach the harness only as an `AgentResult`: grading trusts `returned_ids` alone, while
`answer`, `reasoning` and `extra` are recorded in `meta.json` (`extra` as `agent_extra`). Both
the ids and the reasoning are read out of the artefacts the agent writes while answering, so
neither costs an extra model call: the ids come from the row log the harness held rather than
from the answer prose, and the reasoning is the agent's own step record.
"""

from __future__ import annotations

import csv
import json
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent          # the agent package root -- it holds src/
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

# The adapter contract lives with the grader, which only the reviewers' copy carries. Where it is
# present this file binds to the real contract, so it is the exact binding the scoring harness
# loads; where it is not, the three pieces it needs are declared below so the agent can still be
# driven (the notebook does). The fallback must stay a drop-in for `adapters/base.py`.
_BENCH = HERE.parent / "for-reviewers-only" / "grading"
if _BENCH.is_dir() and str(_BENCH) not in sys.path:
    sys.path.insert(0, str(_BENCH))

try:
    from adapters.base import AgentAdapter, AgentResult, AgentTask   # noqa: E402
except ModuleNotFoundError:                                          # no scoring harness alongside
    from dataclasses import dataclass, field                         # noqa: E402
    from typing import Any                                           # noqa: E402

    @dataclass
    class AgentTask:                                                 # type: ignore[no-redef]
        """One question handed to the adapter."""

        qid: Any
        question: str
        seq: int
        total: int
        db_config: Path | None
        out_dir: Path
        timeout_sec: float | None = None
        metadata: dict = field(default_factory=dict)

    @dataclass
    class AgentResult:                                               # type: ignore[no-redef]
        """What the adapter returns for one task. Grading reads `returned_ids` and `answer`."""

        answer: str = ""
        returned_ids: list = field(default_factory=list)
        reasoning: str = ""
        error: str = ""
        extra: dict = field(default_factory=dict)

    class AgentAdapter:                                              # type: ignore[no-redef]
        """Adapter lifecycle: setup() once per worker, run_task() per question, teardown()."""

        name: str = "adapter"

        def __init__(self, config: dict | None = None, worker_index: int = 0, num_workers: int = 1):
            self.config = dict(config or {})
            self.worker_index = int(worker_index)
            self.num_workers = max(1, int(num_workers))

        def setup(self) -> None:
            """One-time per-worker initialisation. Optional."""

        def teardown(self) -> None:
            """One-time per-worker cleanup. Optional."""

        def run_task(self, task: "AgentTask") -> "AgentResult":
            raise NotImplementedError

        def log(self, message: str) -> None:
            prefix = f"[w{self.worker_index}] " if self.num_workers > 1 else ""
            print(f"{prefix}{message}", flush=True)

        def shard(self, items: list) -> list:
            """Split a resource list across workers; a remainder goes to the earlier workers."""
            if not items:
                return []
            n, w = len(items), self.num_workers
            if w <= 1:
                return list(items)
            base, extra = divmod(n, w)
            start = self.worker_index * base + min(self.worker_index, extra)
            size = base + (1 if self.worker_index < extra else 0)
            return list(items)[start:start + size]


class AgentLoopAdapter(AgentAdapter):
    """The proposed agent: the same tools as configuration (iii), driven inside a correction loop.

    Configuration (adapter yaml):
        model:  { model_id, backend, api_base, api_key, revision, offline, quantize,
                  cuda_devices }
        chat:   { seed, max_steps, max_corrections, max_new_tokens, temperature, cot }

    There is no `agent_dir` key: the agent this adapter drives is the package next to it.
    """

    name = "agent"

    # ── lifecycle ─────────────────────────────────────────────────────────────
    def setup(self) -> None:
        # Imported here and not at module level: resolving the adapter class then costs
        # nothing, and only a worker that actually answers questions needs torch loaded.
        from src import agent                   # noqa: PLC0415 -- deliberately late

        self._agent = agent
        model_cfg = dict(self.config.get("model") or {})
        self._chat_cfg = dict(self.config.get("chat") or {})
        self._model_tag = _safe_token(Path(str(model_cfg.get("model_id", ""))).name)

        if model_cfg.get("backend") == "api":
            # No weights in this process at all: every worker calls the same endpoint, and
            # the server, not the harness, owns that concurrency.
            self.log(f"connecting to {model_cfg.get('api_base')} "
                     f"(model={model_cfg.get('model_id')}) …")
            self._pipe = agent.load_model(
                model_id=model_cfg.get("model_id"),
                backend="api",
                api_base=model_cfg.get("api_base"),
                api_key=model_cfg.get("api_key"),
            )
        else:
            # Each worker loads the weights on its own slice of the configured GPUs, so two
            # workers never land on the same card: [0,1,2,3] with concurrency 2 gives worker 0
            # [0,1] and worker 1 [2,3].
            devices = model_cfg.get("cuda_devices")
            my_devices = self.shard(list(devices)) if devices else None
            self.log(f"loading the model (GPU={my_devices}) …")
            self._pipe = agent.load_model(
                model_id=model_cfg.get("model_id"),
                revision=model_cfg.get("revision"),
                offline=model_cfg.get("offline", False),
                quantize=model_cfg.get("quantize"),
                cuda_devices=my_devices,
            )
        self.log("model ready.")

    def run_task(self, task: AgentTask) -> AgentResult:
        """One request, one answer. This is what the benchmark harness calls."""
        return self.run_turns(task, [task.question])[-1]

    def run_turns(self, task: AgentTask, turns: list[str]) -> list[AgentResult]:
        """Carry a conversation of several user turns and report the state after each one.

Every turn goes to the same `Chat`, so the agent answers the later ones with the earlier ones
still in view. The artefacts are read between turns rather than at the end: the agent rewrites
them in place as the conversation goes on, so by the last turn the earlier ones are no longer
there to read. With more than one turn each turn's copies go to `out_dir/turnN/`, and the last
turn's also to `out_dir` itself, which is where a single-turn task puts them.
        """
        # The agent names its own output files after the model and a timestamp in seconds, so
        # parallel workers need distinct names to keep those paths from colliding.
        worker_model_name = (f"{self._model_tag}-w{self.worker_index}q{task.seq:03d}"
                             if self.num_workers > 1 else None)
        cfg = self._chat_cfg
        chat = self._agent.Chat(
            self._pipe,
            seed=cfg.get("seed"),
            max_steps=cfg.get("max_steps", 12),
            max_corrections=cfg.get("max_corrections", 5),
            max_new_tokens=cfg.get("max_new_tokens", 2048),
            temperature=cfg.get("temperature", 0.0),
            cot=cfg.get("cot", True),
            verbose=False,
            model_name=worker_model_name,
        )

        out_dir = Path(task.out_dir)
        results: list[AgentResult] = []
        for n, text in enumerate(turns, start=1):
            answer = chat.send(text)
            dest = out_dir if len(turns) == 1 else out_dir / f"turn{n}"
            dest.mkdir(parents=True, exist_ok=True)
            ids, extra, reasoning = self._collect(chat, dest)
            if len(turns) > 1 and n == len(turns):
                # The last turn's copies also go where a single-turn task puts them. Copied
                # rather than collected again: a second collect would make the agent write
                # another timestamped set of its own artefacts for no reason.
                for f in dest.iterdir():
                    if f.is_file():
                        shutil.copyfile(f, out_dir / f.name)
            values = _aggregate_values(chat.last_aggregate)
            if values:
                extra["values"] = values
            extra["turn"] = n
            self.log(f"q{task.seq}/{task.total} turn {n}/{len(turns)} ids={len(ids)}")
            results.append(AgentResult(
                answer=answer if isinstance(answer, str) else str(answer),
                returned_ids=ids, reasoning=reasoning, extra=extra))
        return results

    def _collect(self, chat, dest: Path) -> tuple[list, dict, str]:
        """Copy the agent's own artefacts into `dest` and read the ids and reasoning back."""
        ids, extra, reasoning = [], {}, ""
        try:
            history_txt = Path(chat.history(tracking=True))
            devlog, results_csv, reasoning_txt, reasoning_json = _find_agent_artifacts(history_txt)
            if history_txt.exists():
                shutil.copyfile(history_txt, dest / "history.txt")
            if devlog and devlog.exists():
                shutil.copyfile(devlog, dest / "devlog.txt")
            if results_csv and results_csv.exists():
                shutil.copyfile(results_csv, dest / "results.csv")
                ids = _read_ids(dest / "results.csv")
            if reasoning_txt and reasoning_txt.exists():
                shutil.copyfile(reasoning_txt, dest / "reasoning.txt")
            if reasoning_json and reasoning_json.exists():
                shutil.copyfile(reasoning_json, dest / "reasoning.json")
                reasoning = _read_reasoning(dest / "reasoning.json")
        except Exception as e:                  # noqa: BLE001 -- artefacts must not fail a task
            extra["artifact_error"] = f"{type(e).__name__}: {e}"
        return ids, extra, reasoning

    def teardown(self) -> None:
        """Release the model this worker holds. It matters only for `backend: local`, where the
        weights live in this process; with `backend: api` there is nothing to free."""
        self._pipe = None
        try:
            import torch                        # noqa: PLC0415 -- absent on an api-only install
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:                       # noqa: BLE001 -- cleanup must not fail a run
            pass


# ── reading the agent's artefacts ─────────────────────────────────────────────
def _aggregate_values(agg: dict | None) -> dict | None:
    """Map the agent's last `aggregate_molecules` result onto the submission's `values` field.

    For a count or aggregate question the grader (`runner/_grade_benchmark.py`,
    `_reported_values`) reads a reported number from this field instead of parsing one out of
    the answer text. The agent's tool result names the count `matched` and the standard
    deviation `stddev`, while the submission field uses `count` and `std`, so the renaming
    happens here, where agent-internal naming meets the harness convention, rather than in the
    agent itself, which has no reason to know the harness's names.
    """
    if not isinstance(agg, dict) or agg.get("status") != "ok":
        return None
    values = {out_k: agg[in_k] for in_k, out_k in
              (("mean", "mean"), ("min", "min"), ("max", "max"), ("median", "median"),
               ("stddev", "std"))
              if agg.get(in_k) is not None}
    if not values and agg.get("matched") is not None:
        values = {"count": agg["matched"]}
    return values or None


def _safe_token(s: str) -> str:
    return re.sub(r"[^0-9A-Za-z._-]+", "_", str(s)).strip("_") or "x"


def _find_agent_artifacts(history_txt: Path):
    """Map the agent's history file to the sibling logs written under the same timestamp.

    The agent writes outputs/<…>/history/<name>_history_<ts>.txt (history_txt itself, copied by
    the caller) alongside outputs/<…>/devlog/<name>_devlog_<ts>/{*_devlog_*.txt,*_results_*.csv}
    and outputs/<…>/reasoning/<name>_reasoning_<ts>/{*_reasoning_*.txt,*_reasoning_*.json}.
    Returns (devlog_txt, results_csv, reasoning_txt, reasoning_json); any of them may be None.
    """
    m = re.search(r"_history_(\d{8}_\d{6})", history_txt.name)
    if not m:
        return None, None, None, None
    ts = m.group(1)
    run_root = history_txt.parent.parent
    reasoning_txt = reasoning_json = None
    for folder in run_root.glob(f"reasoning/*_reasoning_{ts}"):
        txts = list(folder.glob("*_reasoning_*.txt"))
        jsons = list(folder.glob("*_reasoning_*.json"))
        reasoning_txt = txts[0] if txts else None
        reasoning_json = jsons[0] if jsons else None
        break
    folders = list((run_root / "devlog").glob(f"*_devlog_{ts}"))
    if not folders:
        return None, None, reasoning_txt, reasoning_json
    folder = folders[0]
    txts = list(folder.glob("*_devlog_*.txt"))
    csvs = list(folder.glob("*_results_*.csv"))
    return (txts[0] if txts else None), (csvs[0] if csvs else None), reasoning_txt, reasoning_json


def _read_reasoning(path: Path) -> str:
    """Flatten the agent's reasoning steps into the one string the submission carries.

    The structured json stays in the question folder (reasoning.json); the submission field is
    flat text, so that any system can fill the same field. One line per step, keeping the parts
    that carry reasoning rather than the raw call. Each line starts with the model's own
    sentence(s), followed by the signals the harness reconstructed:

        1. [directive: …] read as: <how the model understood the question> |
           revised vs 1: <what it changed after seeing the result> -> <outcome>
           [harness: <unit conversions / contradiction reasons / warnings>]

    Provenance is kept: `harness:` marks inference the harness did, not the model. A step may
    also be kind="plan" -- with `cot: true` the first turn is a plan and makes no tool call, so
    it has no interpretation and no outcome, and is tagged "[upfront plan]" so that it reads as
    reasoning rather than as a log line.
    """
    doc = json.loads(path.read_text(encoding="utf-8"))
    steps = doc.get("steps") if isinstance(doc, dict) else doc
    if not isinstance(steps, list):
        return ""
    lines = []
    for i, st in enumerate(steps, 1):
        if not isinstance(st, dict):
            continue
        if st.get("kind") == "grounding":
            mark = "passed" if st.get("grounded") else (
                "FAILED, cited molecules absent from the results: "
                + ", ".join(st.get("unsupported_smiles") or []))
            lines.append(f"{i}. harness grounding check: {mark}")
            continue
        parts = []
        if st.get("kind") == "plan":
            parts.append("[upfront plan]")
        if st.get("prompted_by"):
            parts.append(f"[harness directive: {st['prompted_by']}]")
        if st.get("thought"):
            parts.append(str(st["thought"]).strip())
        if st.get("interpretation"):
            parts.append("read as: " + "; ".join(str(c) for c in st["interpretation"]))
        elif st.get("tool"):
            parts.append(f"tool={st['tool']} "
                         f"input={json.dumps(st.get('tool_input', {}), ensure_ascii=False)}")
        rev = st.get("revision") or {}
        if rev.get("changed"):
            parts.append(f"revised vs {rev.get('vs_step')}: " + "; ".join(rev["changed"]))
        if st.get("clarify"):
            parts.append(f"clarify={json.dumps(st['clarify'], ensure_ascii=False)}")
        line = " | ".join(p for p in parts if p)
        out = st.get("outcome") or {}
        if out:
            line += " -> " + ", ".join(f"{k}={v}" for k, v in out.items()
                                       if k != "by" and v is not None)
        hn = st.get("harness_notes") or {}
        flat = [v for k in ("reasons", "notes", "warnings") for v in (hn.get(k) or [])]
        if flat:
            line += "  [harness: " + "; ".join(str(v) for v in flat) + "]"
        if st.get("tool") and st.get("interpretation"):
            line += f"  (tool={st['tool']})"
        lines.append(f"{i}. {line}".strip())
    return "\n".join(lines)


def _read_ids(csv_path: Path) -> list:
    """Return the ids from the LAST search attempt only.

    results.csv accumulates every set of rows the harness held during the question -- one
    `result_no` group per search call, retries included -- not just the one the final answer
    was built on. Only the highest `result_no` is what the agent actually presented.
    """
    with open(csv_path, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None or "id" not in reader.fieldnames:
            return []
        rows = [r for r in reader if r.get("id") not in (None, "")]
    if not rows:
        return []
    if "result_no" in rows[0].keys():
        last_no = max(int(r["result_no"]) for r in rows)
        rows = [r for r in rows if int(r["result_no"]) == last_no]
    return [r["id"] for r in rows]
