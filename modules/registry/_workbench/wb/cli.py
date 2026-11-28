"""workbench: flat, CLI-driven worker delegation (Herdr + one Pi worker per run)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import List, Optional

import typer
from rich.console import Console
from rich.table import Table

from . import ops, store
from .models import RunState
from .store import Refusal
from .tools import agents

app = typer.Typer(add_completion=False, no_args_is_help=True, help=__doc__)
out = Console()
err = Console(stderr=True)

# 0 success; 1 refused or failed gate; 3 the worker reported a non-result outcome.
EXIT = {"launch-failed": 1, "outcome-invalid": 1, "gate-failed": 1, "merge-refused": 1,
        "blocked": 3, "failed": 3, "handoff": 3}


def report(state: RunState, as_json: bool) -> None:
    if as_json:
        print(json.dumps(state.model_dump(by_alias=True)))
    else:
        style = "red" if state.phase in EXIT else "green"
        err.print(f"[bold]{state.run_id}[/]: [{style}]{state.phase}[/]"
                  + (f" — {state.error}" if state.error and state.phase in EXIT else ""))
        err.print(f"  run dir: {store.run_dir(state.run_id)}")
        if state.worktree:
            err.print(f"  worktree: {state.worktree} (workspace {state.workspace_id}, pane {state.pane_id})")
    raise typer.Exit(EXIT.get(state.phase, 0))


def refused(error: Refusal) -> None:
    err.print(f"[red]refused:[/] {error}")
    raise typer.Exit(1)


@app.command(context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def dispatch(
    ctx: typer.Context,
    branch: str = typer.Option(..., help="Task branch (created from --base when absent)."),
    repo: Path = typer.Option(Path("."), help="Any path inside the target repository."),
    base: str = typer.Option("main", help="Base branch; also the merge target."),
    prompt_file: Optional[Path] = typer.Option(None, help="Task prompt file."),
    task: Optional[str] = typer.Option(None, help="Task prompt text."),
    run_id: Optional[str] = typer.Option(None, "--id", help="Run id (default <repo>-<branch>-<utc>)."),
    ref: Optional[str] = typer.Option(None, help="External work item id; metadata only."),
    gate: List[str] = typer.Option([], help="Local gate command run in the worktree (repeatable)."),
    rerun_checks: bool = typer.Option(True, help="Let workbench-verify re-run claimed Nix checks."),
    allow_unknown: bool = typer.Option(False, help="Accept unknown verify verdicts (exit 2)."),
    model: Optional[str] = typer.Option(None, help="Pi --model for the default launcher."),
    timeout: float = typer.Option(30, help="Seconds to observe the launch."),
    accept_setup: Optional[str] = typer.Option(None, help="Reviewed degraded-setup digest."),
    reason: Optional[str] = typer.Option(None, help="Reason for --accept-setup."),
    parent_run: Optional[str] = typer.Option(None, help="Run this task continues (recorded only)."),
    as_json: bool = typer.Option(False, "--json", help="Print the run state as JSON."),
) -> None:
    """Create a Herdr worktree, write the task packet and launch one worker.

    A custom launcher follows `--`; `{prompt}` and `{run_dir}` are substituted.
    """
    if (prompt_file is None) == (task is None):
        err.print("[red]exactly one of --prompt-file or --task is required[/]")
        raise typer.Exit(2)
    launcher = list(ctx.args)
    if launcher[:1] == ["--"]:
        launcher = launcher[1:]
    try:
        text = prompt_file.read_text() if prompt_file else task or ""
        state = ops.dispatch(repo=str(repo), branch=branch, base=base, prompt=text, run_id=run_id,
                             external_ref=ref, gate=gate, rerun_checks=rerun_checks,
                             allow_unknown=allow_unknown, launcher=launcher, model=model,
                             timeout=timeout, accept_setup=accept_setup, reason=reason,
                             parent_run=parent_run)
    except (Refusal, OSError) as error:
        refused(Refusal(str(error)))
    report(state, as_json)


@app.command()
def finish(
    run_id: str = typer.Argument(..., help="Run id."),
    message: Optional[Path] = typer.Option(None, help="Final message file (default <run>/message.md)."),
    merge: bool = typer.Option(False, help="Fast-forward the base branch after verification."),
    push: bool = typer.Option(False, help="Push the merged base to its upstream (implies --merge)."),
    keep_worktree: bool = typer.Option(False, help="Keep the worktree after merging."),
    lock_timeout: float = typer.Option(600, help="Seconds to wait for the repository merge lock."),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Extract and validate the outcome, run the local gate, then optionally merge and clean up."""
    try:
        state = ops.finish(run_id, message=str(message) if message else None, do_merge=merge or push,
                           push=push, keep=keep_worktree, lock_timeout=lock_timeout)
    except ops.Outcome:
        state = store.load_state(run_id)
    except (Refusal, OSError) as error:
        refused(Refusal(str(error)))
    report(state, as_json)


@app.command()
def abort(
    run_id: str = typer.Argument(..., help="Run id."),
    stop: bool = typer.Option(False, help="Terminate a working or blocked worker first."),
    keep_worktree: bool = typer.Option(False, help="Mark aborted without removing the worktree."),
    reason: Optional[str] = typer.Option(None, help="Recorded abort reason."),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Abort a run and tear down its worktree through the verified removal barrier."""
    try:
        state = ops.abort(run_id, do_stop=stop, keep=keep_worktree, reason=reason)
    except (Refusal, OSError) as error:
        refused(Refusal(str(error)))
    report(state, as_json)


@app.command()
def status(
    run_id: Optional[str] = typer.Argument(None, help="Show one run in full."),
    as_json: bool = typer.Option(False, "--json"),
    all_runs: bool = typer.Option(False, "--all", help="Include done and aborted runs."),
) -> None:
    """Join local run state with Herdr agent status."""
    live = agents()

    def agent(state: RunState) -> str:
        if not state.pane_id:
            return "-"
        if live is None:
            return "unknown"
        found = live.get(state.pane_id)
        if found is None:
            return "exited"
        return found.get("agent_status") or "unknown"

    try:
        ids = [run_id] if run_id else store.list_runs()
        states = [store.load_state(i) for i in ids]
    except (Refusal, ValueError) as error:
        refused(Refusal(str(error)))
    if not (run_id or all_runs):
        states = [s for s in states if s.phase not in ("done", "aborted")]
    if as_json:
        rows = [dict(s.model_dump(by_alias=True), agent=agent(s)) for s in states]
        print(json.dumps(rows[0] if run_id else rows))
        return
    table = Table(title="workbench runs")
    for column in ("run", "repo", "branch", "phase", "agent", "pane", "updated"):
        table.add_column(column)
    colors = {"working": "yellow", "blocked": "bold magenta", "exited": "dim"}
    for state in states:
        try:
            task = store.load_task(state.run_id)
            repo, branch = task.repo, task.branch
        except (OSError, ValueError):
            repo = branch = "?"
        a = agent(state)
        table.add_row(state.run_id, repo, branch, state.phase,
                      f"[{colors.get(a, 'default')}]{a}[/]", state.pane_id or "-", state.updated_at[:19])
    out.print(table)
    if run_id and states[0].error:
        out.print(f"[red]error:[/] {states[0].error}")


def main() -> None:
    app(prog_name="workbench")


if __name__ == "__main__":
    sys.exit(main())
