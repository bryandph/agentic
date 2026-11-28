"""Run directories under $XDG_STATE_HOME/workbench; atomic JSON writes."""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Iterator

from .models import RunState, TaskPacket

RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


class Refusal(Exception):
    """A safety gate declined; state and worktree are preserved."""


def state_home() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return Path(base) / "workbench"


def runs_root() -> Path:
    return state_home() / "runs"


def run_dir(run_id: str) -> Path:
    if not RUN_ID.fullmatch(run_id):
        raise Refusal(f"invalid run id: {run_id!r}")
    return runs_root() / run_id


def write_json(path: Path, data: object) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def create(task: TaskPacket) -> Path:
    path = run_dir(task.run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.mkdir()
    except FileExistsError:
        raise Refusal(f"run {task.run_id} already exists: {path}") from None
    write_json(path / "task.json", task.model_dump(by_alias=True))
    return path


def load_task(run_id: str) -> TaskPacket:
    return TaskPacket.model_validate_json((run_dir(run_id) / "task.json").read_text())


def load_state(run_id: str) -> RunState:
    path = run_dir(run_id) / "state.json"
    if not path.exists():
        raise Refusal(f"no such run: {run_id}")
    record = json.loads(path.read_text())
    # Runs recorded before the yield mapping was removed carry a stale key.
    record.pop("yield", None)
    return RunState.model_validate(record)


def save_state(state: RunState) -> None:
    write_json(run_dir(state.run_id) / "state.json", state.model_dump(by_alias=True))


def list_runs() -> list[str]:
    root = runs_root()
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if (p / "state.json").exists())


@contextlib.contextmanager
def lock(name: str, key: str, timeout: float) -> Iterator[Path]:
    """Exclusive advisory lock; one merge per repository at a time."""
    directory = state_home() / "locks"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}-{hashlib.sha256(key.encode()).hexdigest()[:16]}.lock"
    with open(path, "a+") as handle:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise Refusal(f"{name} lock busy for {key} ({path})") from None
                time.sleep(0.1)
        try:
            handle.seek(0)
            handle.truncate()
            handle.write(f"{os.getpid()}\n")
            handle.flush()
            yield path
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
