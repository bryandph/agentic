"""Typed run records. Unknown fields are rejected so seams stay explicit."""

from __future__ import annotations

import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# created → worktree-created → running → (outcome-invalid | blocked | failed |
# handoff | gate-failed | verified) → merged → done. aborted/launch-failed and
# every non-terminal failure keep the worktree and run directory as evidence.
Phase = Literal[
    "created",
    "worktree-created",
    "launch-failed",
    "running",
    "outcome-invalid",
    "blocked",
    "failed",
    "handoff",
    "gate-failed",
    "verified",
    "merge-refused",
    "merged",
    "done",
    "aborted",
]


class TaskPacket(Strict):
    """What a worker is asked to do. Written once at dispatch; never mutated."""

    schema_: Literal["workbench.task/1"] = Field("workbench.task/1", alias="schema")
    run_id: str
    repo: str
    repo_root: str
    branch: str
    base: str
    prompt: str
    # Plain tracker metadata (e.g. an issue id). No tracker API is contacted.
    external_ref: Optional[str] = None
    # Local gate: shell commands run in the worktree after outcome verification.
    gate: list[str] = Field(default_factory=list)
    rerun_checks: bool = True
    allow_unknown: bool = False
    launcher: list[str]
    created_at: str = Field(default_factory=now)
    # Seam for fresh-turn handoffs: a later run may name the run it continues.
    # v1 records it only; nothing resumes sessions automatically.
    parent_run: Optional[str] = None

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Event(Strict):
    ts: str = Field(default_factory=now)
    phase: Phase
    detail: str = ""


class Step(Strict):
    """One external command's evidence, retained verbatim (bounded)."""

    argv: list[str]
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    record: Optional[Any] = None


class RunState(Strict):
    schema_: Literal["workbench.state/1"] = Field("workbench.state/1", alias="schema")
    run_id: str
    phase: Phase = "created"
    updated_at: str = Field(default_factory=now)
    workspace_id: Optional[str] = None
    pane_id: Optional[str] = None
    worktree: Optional[str] = None
    # Local, uncommitted ignore lines dispatch added (e.g. /.serena/).
    local_excludes: list[str] = Field(default_factory=list)
    setup: Optional[Step] = None
    worker: Optional[Step] = None
    outcome_kind: Optional[str] = None
    yield_: Optional[Any] = Field(None, alias="yield")
    verify: Optional[Step] = None
    gate: list[Step] = Field(default_factory=list)
    head: Optional[str] = None
    # Post-verify seam for an automated reviewer; v1 always records "skipped".
    review: Optional[str] = None
    merge: list[Step] = Field(default_factory=list)
    removal: Optional[Step] = None
    error: Optional[str] = None
    events: list[Event] = Field(default_factory=list)

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    def advance(self, phase: Phase, detail: str = "", error: Optional[str] = None) -> None:
        self.phase = phase
        self.updated_at = now()
        if error is not None:
            self.error = error
        self.events.append(Event(phase=phase, detail=detail))
