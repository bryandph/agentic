"""Dispatch, finish, abort. Each failure preserves the run directory and worktree."""

from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import signal
import time
from pathlib import Path
from typing import Any, Optional

from . import store
from .models import Event, RunState, TaskPacket
from .store import Refusal
from .tools import agents, git, herdr, run, tool

NON_RESULT = {
    "blocked:decision": "blocked",
    "blocked:approval": "blocked",
    "blocked:environment": "blocked",
    "blocked:external": "blocked",
    "failed": "failed",
    "handoff": "handoff",
}
LIVE = ("working", "blocked")
FINISHABLE = {"running", "launch-failed", "outcome-invalid", "blocked", "failed", "handoff",
              "gate-failed", "verified", "merge-refused", "merged"}


class Outcome(Exception):
    """The worker reported a typed non-result outcome; not a tool failure."""


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-.") or "run"


def main_checkout(path: str) -> str:
    common = git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
    listing = run(["git", "--git-dir", common, "worktree", "list", "--porcelain", "-z"])
    first = listing.stdout.split("\0")[0]
    if listing.exit_code or not first.startswith("worktree "):
        raise Refusal("cannot resolve the repository's main checkout")
    return os.path.realpath(first[len("worktree "):])


def pick(data: Any, *path: str) -> Optional[str]:
    for key in path:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data if isinstance(data, str) and data else None


# Tool state created on startup in every fresh worktree (the Serena MCP creates
# .serena/ when absent). Excluded locally so the clean-tree gate and removal
# barrier stay strict for everything else.
TOOL_STATE = ("/.serena/",)


def exclude_tool_state(worktree: str) -> list[str]:
    added = []
    common = Path(git(worktree, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    exclude = common / "info" / "exclude"
    for pattern in TOOL_STATE:
        probe = pattern.strip("/") + "/"
        if not run(["git", "-C", worktree, "check-ignore", "-q", "--no-index", probe]).exit_code:
            continue
        exclude.parent.mkdir(parents=True, exist_ok=True)
        existing = exclude.read_text() if exclude.exists() else ""
        separator = "" if not existing or existing.endswith("\n") else "\n"
        exclude.write_text(existing + separator + f"# added by workbench dispatch\n{pattern}\n")
        added.append(f"{exclude}: {pattern}")
    return added


def await_shell(pane: str, timeout: float) -> None:
    """A fresh Herdr pane needs a moment before its shell owns the foreground."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            info = herdr("pane", "process-info", "--pane", pane, timeout=10).get("process_info", {})
        except Refusal:
            info = {}
        shell, foreground = info.get("shell_pid"), info.get("foreground_processes") or []
        if shell and foreground and all(p.get("pid") == shell for p in foreground):
            return
        if time.monotonic() >= deadline:
            raise Refusal(f"pane {pane} shell not ready within {timeout:g}s")
        time.sleep(0.25)


def render_prompt(task: TaskPacket, worktree: str, directory: Path) -> str:
    assignment = {"repo": task.repo, "branch": task.branch, "run": task.run_id}
    if task.external_ref:
        assignment["issue"] = task.external_ref
    ref = f", work item {task.external_ref}" if task.external_ref else ""
    message = directory / "message.md"
    return f"""{task.prompt.rstrip()}

---

Workbench run `{task.run_id}`: repository `{task.repo}`, branch `{task.branch}` from `{task.base}`{ref}.
You are the only agent on this task, in the isolated worktree `{worktree}`.

- If you need an operator decision or approval, ask with `ask_user` in this session.
  The operator answers in this pane; there is no relay.
- Commit your work on `{task.branch}` and leave the worktree clean. Do not merge, push,
  rebase the base branch or remove the worktree: `workbench finish` verifies and merges.
- Leave `.serena/` in place; it is ignored. Do not move or delete files you did not
  create to make the tree clean. If other tool state you did not author is
  untracked and not ignored, report `blocked:environment` with the paths instead.
- Finish by writing your final message to `{message}`. It must contain exactly one
  fenced block whose opening line is exactly ```agentic-outcome, holding one
  `agentic.outcome/1` JSON record with `"assignment": {json.dumps(assignment)}`.
  Check it with `{tool("OUTCOME")} extract {message} | {tool("OUTCOME")} validate -`.
- A `result` needs evidence the receiver can re-measure, for example
  `{{"type":"git-ref","remote":".","ref":"refs/heads/{task.branch}","sha":"<full sha>"}}` or
  `{{"type":"check","attr":"<check>","exitCode":0}}`. Use `blocked:decision`,
  `blocked:approval`, `blocked:environment`, `blocked:external`, `failed` or `handoff`
  when you cannot deliver a result. See the outcome contract for each body.
- End your reply with the same block.
"""


def dispatch(*, repo: str, branch: str, base: str, prompt: str, run_id: Optional[str],
             external_ref: Optional[str], gate: list[str], rerun_checks: bool,
             allow_unknown: bool, launcher: list[str], model: Optional[str],
             timeout: float, accept_setup: Optional[str], reason: Optional[str],
             parent_run: Optional[str]) -> RunState:
    root = main_checkout(os.path.abspath(repo))
    name = os.path.basename(root)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S")
    run_id = run_id or f"{name}-{slug(branch)}-{stamp}"
    directory = store.run_dir(run_id)
    prompt_path = directory / "prompt.md"
    if not launcher:
        launcher = ["pi", "--name", f"worker-{name}-{run_id}"]
        if model:
            launcher += ["--model", model]
        launcher.append("@{prompt}")
    elif model:
        raise Refusal("--model applies to the default launcher only")
    launcher = [a.replace("{prompt}", str(prompt_path)).replace("{run_dir}", str(directory)) for a in launcher]
    task = TaskPacket(run_id=run_id, repo=name, repo_root=root, branch=branch, base=base,
                      prompt=prompt, external_ref=external_ref, gate=gate,
                      rerun_checks=rerun_checks, allow_unknown=allow_unknown,
                      launcher=launcher, parent_run=parent_run)
    store.create(task)
    state = RunState(run_id=run_id)
    state.advance("created", "task packet written")
    store.save_state(state)
    try:
        created = herdr("worktree", "create", "--cwd", root, "--branch", branch, "--base", base,
                        "--label", run_id, "--no-focus", timeout=300)
        state.workspace_id = pick(created, "workspace", "workspace_id") or pick(created, "worktree", "open_workspace_id")
        state.pane_id = pick(created, "root_pane", "pane_id")
        path = pick(created, "worktree", "path") or pick(created, "workspace", "worktree", "checkout_path")
        if not (state.workspace_id and state.pane_id and path):
            raise Refusal("herdr worktree create returned no workspace, pane or path")
        state.worktree = os.path.realpath(path)
        state.advance("worktree-created", f"workspace {state.workspace_id}, pane {state.pane_id}")
        store.save_state(state)
        state.local_excludes = exclude_tool_state(state.worktree)
        if state.local_excludes:
            state.events.append(Event(phase="worktree-created", detail="local exclude: " + "; ".join(state.local_excludes)))
        state.setup = run([tool("SETUP"), "--worktree", state.worktree], timeout=3600)
        prompt_path.write_text(render_prompt(task, state.worktree, directory))
        await_shell(state.pane_id, max(timeout, 30))
        argv = [tool("WORKER_START"), "--pane", state.pane_id, "--worktree", state.worktree,
                "--timeout", str(timeout)]
        if accept_setup:
            argv += ["--accept-setup", accept_setup, "--reason", reason or ""]
        state.worker = run(argv + ["--", *launcher], timeout=timeout + 120, parse=True)
        status = (state.worker.record or {}).get("status")
        if status in ("started", "blocked"):
            state.advance("running", f"worker {status}")
        else:
            reason_text = (state.worker.record or {}).get("reason") or state.worker.stderr.strip()
            state.advance("launch-failed", f"worker-start {status or 'error'}",
                          error=f"worker not started: {status}: {reason_text}")
    except Refusal as error:
        state.advance("launch-failed", "dispatch refused", error=str(error))
    store.save_state(state)
    return state


def clean_tree(path: str, untracked: str = "all") -> list[str]:
    status = git(path, "status", "--porcelain=v1", f"--untracked-files={untracked}", "--ignore-submodules=none")
    return [line for line in status.splitlines() if line]


def require_stopped(state: RunState) -> None:
    if not state.pane_id:
        return
    listing = agents()
    if listing is None:
        raise Refusal("cannot query Herdr agents; refusing while the worker may be live")
    status = (listing.get(state.pane_id) or {}).get("agent_status")
    if status in LIVE:
        raise Refusal(f"worker in pane {state.pane_id} is {status}; answer or stop it first")


def check_assignment(task: TaskPacket, outcome: dict) -> list[str]:
    assignment = outcome.get("assignment", {})
    problems = []
    if assignment.get("repo") != task.repo:
        problems.append(f"assignment.repo {assignment.get('repo')!r} is not {task.repo!r}")
    for key, expected in (("branch", task.branch), ("run", task.run_id), ("issue", task.external_ref)):
        if key in assignment and expected is not None and assignment[key] != expected:
            problems.append(f"assignment.{key} {assignment[key]!r} is not {expected!r}")
    return problems


def verify(task: TaskPacket, state: RunState, message: Optional[str]) -> None:
    directory = store.run_dir(task.run_id)
    target = directory / "message.md"
    if message:
        if os.path.realpath(message) != os.path.realpath(target):
            shutil.copyfile(message, target)
    if not target.exists():
        state.advance("outcome-invalid", "no final message", error=f"worker wrote no {target}")
        return
    outcome_path = directory / "outcome.json"
    extracted = run([tool("OUTCOME"), "extract", str(target)])
    if extracted.exit_code:
        state.advance("outcome-invalid", "extract failed", error=extracted.stderr.strip())
        return
    outcome_path.write_text(extracted.stdout)
    validated = run([tool("OUTCOME"), "validate", str(outcome_path)])
    if validated.exit_code:
        state.advance("outcome-invalid", "validate failed", error=validated.stderr.strip())
        return
    outcome = json.loads(extracted.stdout)
    problems = check_assignment(task, outcome)
    if problems:
        state.advance("outcome-invalid", "assignment mismatch", error="; ".join(problems))
        return
    state.outcome_kind = outcome["kind"]
    state.yield_ = run([tool("OUTCOME"), "yield", str(outcome_path)], parse=True).record
    if outcome["kind"] != "result":
        state.advance(NON_RESULT[outcome["kind"]], outcome["kind"], error=outcome.get("summary") or outcome["kind"])
        raise Outcome(outcome["kind"])
    worktree = state.worktree or ""
    head = git(worktree, "rev-parse", "--verify", f"refs/heads/{task.branch}^{{commit}}")
    if git(worktree, "rev-parse", "HEAD") != head:
        state.advance("gate-failed", "worktree HEAD is not the task branch", error="worktree HEAD moved off the branch")
        return
    dirty = clean_tree(worktree)
    if dirty:
        state.advance("gate-failed", "dirty worktree", error="uncommitted paths: " + json.dumps(dirty[:20]))
        return
    state.head = head
    argv = [tool("VERIFY")] + (["--rerun-checks"] if task.rerun_checks else []) + [str(outcome_path)]
    state.verify = run(argv, cwd=worktree, parse=True)
    (directory / "verify.json").write_text(state.verify.stdout)
    code = state.verify.exit_code
    if not (code == 0 or (code == 2 and task.allow_unknown)):
        verdict = {1: "evidence mismatch or invalid", 2: "unknown evidence (no --allow-unknown)"}.get(code, f"exit {code}")
        state.advance("gate-failed", "workbench-verify", error=f"workbench-verify: {verdict}")
        return
    state.gate = []
    for command in task.gate:
        step = run(["sh", "-c", command], cwd=worktree)
        state.gate.append(step)
        if step.exit_code:
            state.advance("gate-failed", command, error=f"gate command failed (exit {step.exit_code}): {command}")
            return
    if git(worktree, "rev-parse", f"refs/heads/{task.branch}") != head or clean_tree(worktree):
        state.advance("gate-failed", "gate changed the worktree", error="gate commands changed the branch or worktree")
        return
    # Seam: an automated reviewer (e.g. open-code-review) would decide here.
    state.review = "skipped"
    state.advance("verified", f"{head[:12]} verified locally")


def merge(task: TaskPacket, state: RunState, push: bool, lock_timeout: float) -> None:
    root = task.repo_root
    common = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    with store.lock("merge", os.path.realpath(common), lock_timeout):
        current = git(root, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
        problems = []
        if current != task.base:
            problems.append(f"main checkout is on {current or 'a detached HEAD'!r}, not {task.base!r}")
        elif clean_tree(root, "no"):
            problems.append("main checkout has uncommitted changes")
        tip = git(root, "rev-parse", "--verify", f"refs/heads/{task.branch}^{{commit}}", check=False)
        if tip != state.head:
            problems.append(f"branch tip {tip[:12] or 'missing'} is not the verified {(state.head or '')[:12]}")
        if not problems and run(["git", "-C", root, "merge-base", "--is-ancestor", task.base, state.head or ""]).exit_code:
            problems.append(f"{task.branch} is not a fast-forward of {task.base}; rebase it and finish again")
        if problems:
            state.advance("merge-refused", "merge refused", error="; ".join(problems))
            return
        step = run(["git", "-C", root, "merge", "--ff-only", state.head or ""])
        state.merge.append(step)
        if step.exit_code:
            state.advance("merge-refused", "git merge --ff-only failed", error=step.stderr.strip())
            return
        state.advance("merged", f"{task.base} fast-forwarded to {(state.head or '')[:12]}")
        store.save_state(state)
        if push:
            push_base(task, state)


def push_base(task: TaskPacket, state: RunState) -> None:
    root = task.repo_root
    remote = git(root, "config", f"branch.{task.base}.remote", check=False)
    dest = git(root, "config", f"branch.{task.base}.merge", check=False)
    if not remote or not dest:
        raise Refusal(f"{task.base} has no upstream; nothing pushed (merge kept locally)")
    step = run(["git", "-C", root, "push", remote, f"{state.head}:{dest}"], timeout=600)
    state.merge.append(step)
    if step.exit_code:
        raise Refusal(f"push to {remote} {dest} failed: {step.stderr.strip()[:500]}")
    state.events.append(Event(phase="merged", detail=f"pushed {remote} {dest}"))


def remove(state: RunState) -> bool:
    if not (state.workspace_id and state.worktree):
        return True
    state.removal = run([tool("REMOVE"), "--workspace", state.workspace_id, "--worktree", state.worktree],
                        timeout=3600, parse=True)
    if state.removal.exit_code:
        state.error = "worktree removal refused: " + str((state.removal.record or {}).get("reason") or state.removal.stderr)
        return False
    return True


def finish(run_id: str, *, message: Optional[str], do_merge: bool, push: bool, keep: bool,
           lock_timeout: float) -> RunState:
    task, state = store.load_task(run_id), store.load_state(run_id)
    if state.phase not in FINISHABLE:
        raise Refusal(f"run {run_id} is {state.phase}; nothing to finish")
    # Each attempt reports its own error; earlier refusals stay in events.
    state.error = None
    try:
        if state.phase != "merged":
            require_stopped(state)
            verify(task, state, message)
            store.save_state(state)
            if state.phase != "verified" or not do_merge:
                return state
            merge(task, state, push, lock_timeout)
        elif push:
            push_base(task, state)
        store.save_state(state)
        if state.phase == "merged" and not keep:
            if remove(state):
                state.advance("done", "worktree removed")
    except Refusal as error:
        state.error = str(error)
        state.events.append(Event(phase=state.phase, detail=str(error)))
        raise
    finally:
        store.save_state(state)
    return state


def stop(state: RunState, wait: float = 15) -> None:
    info = herdr("pane", "process-info", "--pane", state.pane_id or "").get("process_info", {})
    shell, group = info.get("shell_pid"), info.get("foreground_process_group_id")
    if not group or group == shell:
        return
    os.killpg(int(group), signal.SIGTERM)
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        listing = agents() or {}
        if (listing.get(state.pane_id) or {}).get("agent_status") not in LIVE:
            return
        time.sleep(0.2)
    raise Refusal(f"worker in pane {state.pane_id} did not stop within {wait:g}s")


def abort(run_id: str, *, do_stop: bool, keep: bool, reason: Optional[str]) -> RunState:
    state = store.load_state(run_id)
    if state.phase in ("done", "merged"):
        raise Refusal(f"run {run_id} is {state.phase}; abort would discard a merge record")
    state.error = None
    try:
        if state.pane_id:
            listing = agents()
            status = (listing or {}).get(state.pane_id, {}).get("agent_status")
            if listing is None:
                raise Refusal("cannot query Herdr agents; refusing while the worker may be live")
            if status in LIVE:
                if not do_stop:
                    raise Refusal(f"worker is {status}; pass --stop to terminate it")
                stop(state)
        detail = reason or "aborted by operator"
        if keep or remove(state):
            state.advance("aborted", detail + ("; worktree kept" if keep else "; worktree removed"))
        else:
            state.advance("aborted", detail + "; worktree preserved (removal refused)", error=state.error)
            raise Refusal(state.error or "worktree removal refused")
    finally:
        store.save_state(state)
    return state
