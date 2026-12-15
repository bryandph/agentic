# Flat worker delegation (`workbench`)

An operator or authorized caller dispatches one task to one worker. The worker
runs in a Herdr worktree, asks questions with `ask_user` in its pane and returns
one `agentic.outcome/1` record. Each run uses at most one model context.
`workbench finish` verifies the result locally and keeps the worktree for review.
Integration requires `--merge` or `--push`. Workbench does not consult a tracker,
wait for CI or grant permission to merge.

The CLI invokes `herdr` for its local worktree and pane operations. A graphical
client such as Sheprd can display sessions. Herdr Core's remote terminal support
alone does not move Workbench run state, prepare a remote checkout or provision
a sandbox. See the [runner contract](runner-contract.md#known-gaps) for the
boundaries of this implementation.

The CLI is built with typer, pydantic and rich from the consumer's nixpkgs. It is in
this repository's contributor shell and `packages.<system>.workbench`, and consumers
can build it with `config.agentic.worktreeLib.workbenchScript pkgs`, which bakes that
consumer's worktree setup, worker start and removal barrier. It is not yet in the
consumer shell bootstrap.

## Lifecycle

```sh
workbench dispatch --repo . --branch feat/x --base main --prompt-file task.md \
  [--ref BPH-104] [--gate 'nix flake check'] [--model provider/id] [--id <run-id>]
workbench status            # rich table: run, repo, branch, phase, Herdr agent, pane
workbench status <run> --json
workbench finish <run>      # validate + verify + gate; keeps the worktree
workbench finish <run> --merge [--push]   # ...then ff-merge, push, remove the worktree
workbench abort <run> [--stop] [--keep-worktree] [--reason text]
```

`dispatch` resolves the repository's main checkout, writes `task.json`, and runs
`herdr worktree create --cwd <main> --branch <branch> --base <base> --label <run>
--no-focus`. It then runs `workbench-worktree-setup` and renders `prompt.md`: the task
text plus the run contract (ask in-pane, commit on the branch, do not merge, do not
move unauthored files to fake a clean tree, write the final message to
`<run>/message.md`). The Serena MCP creates `.serena/` when it starts in a fresh
worktree. If the repository does not ignore it, dispatch appends `/.serena/` once to
the shared, uncommitted `$GIT_COMMON_DIR/info/exclude` and records that in
`state.local_excludes`, so the clean-tree gate and removal barrier stay strict for
everything else. Committing the ignore line (`workbench-serena-ignore`) is still
preferred. Finally it calls `workbench-worker-start` with
the default launcher `pi --name worker-<repo>-<run> @<run>/prompt.md`. The worker is
an ordinary interactive Pi session, so an `ask_user` dialog makes Herdr report the
pane as `blocked` and the operator answers in that pane. A custom launcher follows
`--`; `{prompt}` and `{run_dir}` are substituted in its arguments. `--model` applies
only to the default launcher. Degraded setup still requires `--accept-setup <digest>
--reason <text>`, exactly as for `workbench-worker-start`.

`finish` refuses while Herdr reports the worker `working` or `blocked`, or when Herdr
cannot be queried. It then:

1. Reads `<run>/message.md` (or copies `--message FILE` there), and runs
   `workbench-outcome extract` and `validate`. The record's `assignment.repo` must
   match the task, and any `branch`, `run` or `issue` it carries must match too.
2. Reports a non-`result` outcome (`blocked:*`, `failed`, `handoff`) as the phase
   `blocked`, `failed` or `handoff` and exits 3.
   Nothing is merged.
3. For a `result`, requires the worktree HEAD to be the task branch with no dirty or
   untracked paths, and runs `workbench-verify --rerun-checks` (unless the task was
   dispatched with `--no-rerun-checks`) in the worktree. Exit 0 passes. Unknown
   verdicts (exit 2) fail unless dispatched with `--allow-unknown`.
4. Runs each `--gate` command with `sh -c` in the worktree, in order. Examples are a
   repository test command, `prek run --all-files`, or `nix flake check`. The branch
   and tree must be unchanged afterwards.
5. Records `review: "skipped"`. This is the seam where an automated reviewer would
   decide later. The phase becomes `verified`.

With `--merge`, `finish` takes an exclusive lock on
`$XDG_STATE_HOME/workbench/locks/merge-<hash>.lock` (keyed by the repository's
common Git dir, waiting up to `--lock-timeout`, default 600 s). The main checkout
must be on the base branch with no uncommitted tracked changes. The branch tip must
still be the verified commit, and the branch must be a fast-forward of the base.
Then it runs `git merge --ff-only <verified sha>`. `--push` (implies `--merge`)
pushes that commit to the base's configured upstream (`branch.<base>.remote` and
`.merge`), and refuses if none is configured. After a merge it removes the worktree
through `workbench-worktree-remove`, keeping the branch, unless `--keep-worktree` is
given. A diverged branch is refused, never rebased: rebase it in the worktree and
finish again. No CI result is awaited.

`abort` refuses a live worker unless `--stop` is given. `--stop` sends SIGTERM to the
pane's foreground process group (never the pane's shell) and waits for Herdr to stop
reporting `working` or `blocked`. It then removes the worktree through the same
barrier, or records the abort and keeps the worktree with `--keep-worktree`. A
refused removal (for example dirty paths) keeps the worktree and records the reason.

## State

Each run lives in `$XDG_STATE_HOME/workbench/runs/<run-id>/` (default
`~/.local/state`): `task.json` (`workbench.task/1`, written once), `state.json`
(`workbench.state/1`), `prompt.md`, `message.md`, `outcome.json` and `verify.json`.
`state.json` keeps every external step's argv, exit code, bounded output and parsed
record, plus an event log. Both models reject unknown fields.

| Phase | Meaning |
| --- | --- |
| `created`, `worktree-created` | Dispatch in progress. |
| `launch-failed` | Worktree creation, setup or worker start failed. `finish` is still allowed, in case the worker did start. |
| `running` | The worker was observed `working` or `blocked`. |
| `outcome-invalid` | No message, extraction or validation failed, or the assignment does not match. |
| `blocked`, `failed`, `handoff` | The worker reported that kind (exit 3). |
| `gate-failed` | Dirty tree, verify mismatch or unknown, or a failing gate command. |
| `verified` | Ready to merge. |
| `merge-refused` | Lock acquired, but the merge preconditions failed. |
| `merged` | Base fast-forwarded; worktree removal pending or refused. |
| `done` | Merged and worktree removed. |
| `aborted` | Operator abort; the worktree may be kept (see `error`). |

Every failure keeps the run directory and the worktree. Fix the cause and run
`finish` again: it re-extracts and re-verifies from the current message and branch.
`status` hides `done` and `aborted` runs unless `--all` is given. Its agent column is
Herdr's `agent_status` for the run's pane (`working`, `blocked`, `idle`, `done`), or
`exited` when Herdr no longer lists that pane. Exit codes: 0 success, 1 refusal or
failed gate, 2 usage error, 3 the worker reported a non-result outcome.

## Seams (not built in v1)

- Fresh-turn handoffs: `task.json` has `parent_run`, and `outcome.json` carries the
  typed outcome a follow-up run would consume. Nothing resumes sessions.
- Automated review: `state.review` is set between verification and merge.
- Tracker coupling: `--ref` is plain metadata, passed to the worker as
  `assignment.issue`. No tracker API is contacted.
- No daemon, operator inbox or CI wait: `status` is computed on demand from local
  state and `herdr agent list`.

## Offline check

`nix build .#checks.<system>.workbench-cli` drives the packaged CLI against real Git
repositories, a PATH-faked Herdr and a scripted worker. It uses the real
`workbench-worker-start`, removal barrier and outcome CLIs. It covers dispatch state
and Herdr calls, live-worker refusal, outcome extraction, validation and assignment
checks, verify mismatches, dirty trees and failing gate commands, non-result exit
codes, lock timeout and serialization of concurrent merges, dirty main checkouts,
push, abort with `--stop`, refused removal, and dispatch failures. Failed runs keep
their worktrees. No tracker, model or network is used.
