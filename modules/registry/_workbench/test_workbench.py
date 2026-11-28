"""Offline fixtures: real Git, PATH-faked Herdr, a scripted worker; no tracker or model."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

workbench = sys.argv[1]
root = Path(tempfile.mkdtemp()).resolve()
os.environ.update(HOME=str(root / "home"), XDG_STATE_HOME=str(root / "state"),
                  GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=str(root / "gitconfig"),
                  STATE=str(root / "herdr.json"), LOG=str(root / "herdr.log"))
(root / "home").mkdir()
(root / "gitconfig").write_text("[user]\n\temail = fixture@example.invalid\n\tname = Fixture\n"
                                "[init]\n\tdefaultBranch = main\n[protocol \"file\"]\n\tallow = always\n")
bindir = root / "bin"
bindir.mkdir()
os.environ["PATH"] = str(bindir) + os.pathsep + os.environ["PATH"]
runs = root / "state" / "workbench" / "runs"


def executable(name, source):
    path = bindir / name
    path.write_text("#!" + sys.executable + "\n" + source)
    path.chmod(0o755)


executable("herdr", r'''
import json, os, signal, subprocess, sys
from pathlib import Path
args = sys.argv[1:]
path = Path(os.environ["STATE"])
state = json.loads(path.read_text()) if path.exists() else {"n": 0, "panes": {}, "ws": {}}
with open(os.environ["LOG"], "a") as log:
    log.write(json.dumps(args) + "\n")

def save():
    path.write_text(json.dumps(state))

def opt(name):
    return args[args.index(name) + 1]

def status(pane):
    p = state["panes"][pane]
    if p.get("pgid"):
        try:
            os.killpg(p["pgid"], 0)
        except OSError:
            return "done"
    return p.get("status")

def emit(result):
    print(json.dumps({"result": result}))

if args[:2] == ["worktree", "create"]:
    if state.get("fail_create"):
        print("worktree_create_failed", file=sys.stderr); sys.exit(1)
    repo, branch, base = opt("--cwd"), opt("--branch"), opt("--base")
    state["n"] += 1
    ws = "w%d" % state["n"]
    pane = ws + ":p1"
    checkout = str(Path(repo).parent / "trees" / branch.replace("/", "-"))
    known = subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "refs/heads/" + branch], capture_output=True).returncode == 0
    subprocess.check_call(["git", "-C", repo, "worktree", "add", "-q", checkout] + ([branch] if known else ["-b", branch, base]))
    state["ws"][ws] = {"path": checkout, "repo": repo}
    state["panes"][pane] = {"ws": ws, "cwd": checkout, "launched": False, "status": None, "warmup": 3}
    save()
    emit({"type": "worktree_created", "workspace": {"workspace_id": ws, "worktree": {"checkout_path": checkout}},
          "worktree": {"path": checkout, "branch": branch, "open_workspace_id": ws},
          "tab": {"tab_id": ws + ":t1"}, "root_pane": {"pane_id": pane, "workspace_id": ws}})
elif args[:2] == ["pane", "get"] or args[:2] == ["agent", "get"]:
    p = state["panes"].get(args[2])
    if p is None:
        sys.exit(1)
    info = {"pane_id": args[2], "workspace_id": p["ws"], "cwd": p["cwd"],
            "agent": "pi" if p["launched"] and not p.get("exited") else None, "agent_status": status(args[2])}
    emit({"pane": info} if args[0] == "pane" else {"agent": info})
elif args[:2] == ["pane", "process-info"]:
    p = state["panes"][opt("--pane")]
    if p.get("warmup"):
        p["warmup"] -= 1
        save()
        emit({"process_info": {"shell_pid": 1, "foreground_process_group_id": None, "foreground_processes": []}})
        sys.exit(0)
    group = p.get("pgid") or (2 if p["launched"] and not p.get("exited") else 1)
    if p.get("pgid") and status(opt("--pane")) == "done":
        group = 1
    emit({"process_info": {"shell_pid": 1, "foreground_process_group_id": group,
                           "foreground_processes": [{"pid": group}]}})
elif args[:2] == ["pane", "run"]:
    p = state["panes"][args[2]]
    p["launched"] = True
    p["status"] = "working"
    save()
    result = subprocess.run(args[3], shell=True, cwd=p["cwd"], capture_output=True, text=True)
    state = json.loads(path.read_text())
    state["panes"][args[2]]["tail"] = result.stdout + result.stderr
    if result.returncode:
        # The launcher exited: no agent, the shell is foreground again.
        state["panes"][args[2]].update(status=None, exited=True)
    save()
    emit({})
elif args[:2] == ["pane", "read"]:
    print(state["panes"][args[2]].get("tail", ""))
elif args[:2] == ["agent", "wait"]:
    sys.exit(1)
elif args[:2] == ["agent", "explain"]:
    print(json.dumps({"state": "idle"}))
elif args[:2] == ["agent", "list"]:
    emit({"agents": [{"pane_id": k, "workspace_id": p["ws"], "agent": "pi", "agent_status": status(k)}
                     for k, p in state["panes"].items() if p["launched"]]})
elif args[:2] == ["workspace", "get"]:
    w = state["ws"].get(args[2])
    if w is None:
        sys.exit(1)
    emit({"workspace": {"workspace_id": args[2], "worktree": {"checkout_path": w["path"]}}})
elif args[:2] == ["worktree", "list"]:
    emit({"worktrees": [{"open_workspace_id": k, "path": w["path"]} for k, w in state["ws"].items()]})
elif args[:2] == ["worktree", "remove"]:
    ws = opt("--workspace")
    w = state["ws"][ws]
    code = subprocess.call(["git", "-C", w["repo"], "worktree", "remove", w["path"]] + (["--force"] if "--force" in args else []))
    if code:
        sys.exit(code)
    del state["ws"][ws]
    state["panes"] = {k: p for k, p in state["panes"].items() if p["ws"] != ws}
    save()
    emit({"type": "worktree_removed"})
else:
    sys.exit(90)
''')

# The worker: commits in its worktree, then writes the requested final message.
worker = root / "worker.py"
worker.write_text(r'''
import hashlib, json, os, subprocess, sys
from pathlib import Path
run_dir, scenario, prompt = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
assert "message.md" in prompt.read_text() and "ask_user" in prompt.read_text()
task = json.loads((run_dir / "task.json").read_text())
# Like the Serena MCP on startup: tool state appears in every fresh worktree.
Path(".serena").mkdir(exist_ok=True)
Path(".serena/project.yml").write_text("project_name: fixture\n")
Path("work.txt").write_text(task["branch"] + " " + scenario + "\n")
subprocess.check_call(["git", "add", "work.txt"])
subprocess.check_call(["git", "commit", "-qm", "feat: " + scenario])
sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
assignment = {"repo": task["repo"], "branch": task["branch"], "run": task["run_id"]}
evidence = [{"type": "git-ref", "remote": ".", "ref": "refs/heads/" + task["branch"], "sha": sha},
            {"type": "file", "path": "work.txt", "sha256": hashlib.sha256(Path("work.txt").read_bytes()).hexdigest()}]
record = {"schema": "agentic.outcome/1", "kind": "result", "assignment": assignment,
          "summary": "Done.", "result": {"evidence": evidence}}
if scenario == "decision":
    record = {"schema": "agentic.outcome/1", "kind": "blocked:decision", "assignment": assignment,
              "summary": "Pick one.", "decision": {"id": "pick", "question": "Which?", "context": "Two ways.",
              "options": [{"id": "a", "label": "A", "consequences": "x"}, {"id": "b", "label": "B", "consequences": "y"}],
              "recommendation": "a", "scope": "This choice only."}}
if scenario == "mismatch":
    evidence[1]["sha256"] = "0" * 64
if scenario == "wrong-run":
    assignment["run"] = "someone-else"
if scenario == "dirty":
    Path("stray.txt").write_text("uncommitted\n")
block = "```agentic-outcome\n" + json.dumps(record) + "\n```\n"
if scenario == "two-blocks":
    block += block
if scenario != "silent":
    (run_dir / "message.md").write_text("Final report.\n\n" + block)
''')


def git(cwd, *args):
    return subprocess.check_output(["git", "-C", str(cwd), *args], text=True).strip()


def make_repo(name, remote=False):
    repo = root / name / "repo"
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    (repo / "README").write_text("fixture\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "init")
    if remote:
        bare = root / name / "origin.git"
        subprocess.check_call(["git", "init", "-q", "--bare", str(bare)])
        git(repo, "remote", "add", "origin", str(bare))
        git(repo, "push", "-q", "-u", "origin", "main")
    return repo


def wb(*args, code=None, env=None):
    result = subprocess.run([workbench, *args], capture_output=True, text=True, env=dict(os.environ, **(env or {})))
    if code is not None:
        assert result.returncode == code, (args, result.returncode, result.stdout, result.stderr)
    return result


def dispatch(repo, branch, scenario, *extra, code=0):
    result = wb("dispatch", "--repo", str(repo), "--branch", branch, "--id", branch.replace("/", "-"),
                "--task", "Do " + scenario, "--json", "--timeout", "5", *extra, "--",
                sys.executable, str(worker), "{run_dir}", scenario, "{prompt}", code=code)
    return json.loads(result.stdout) if result.stdout.strip() else None


def state(run_id):
    return json.loads((runs / run_id / "state.json").read_text())


def herdr_state():
    return json.loads(Path(os.environ["STATE"]).read_text())


def set_status(pane, status):
    data = herdr_state()
    data["panes"][pane]["status"] = status
    Path(os.environ["STATE"]).write_text(json.dumps(data))


def finish(run_id, *extra, code):
    result = wb("finish", run_id, "--json", *extra, code=code)
    return json.loads(result.stdout) if result.stdout.strip() else result


# Dispatch writes the packet and state, creates one worktree and launches once.
repo = make_repo("main", remote=True)
s = dispatch(repo, "feat/happy", "happy", "--ref", "BPH-1", "--gate", "test -f work.txt")
assert s["phase"] == "running", s
task = json.loads((runs / "feat-happy" / "task.json").read_text())
assert task["schema"] == "workbench.task/1" and task["external_ref"] == "BPH-1"
assert task["repo"] == "repo" and task["base"] == "main" and task["parent_run"] is None
assert task["launcher"][-1].endswith("feat-happy/prompt.md"), task["launcher"]
assert s["worker"]["record"]["status"] == "started"
assert Path(s["worktree"]).is_dir() and git(s["worktree"], "branch", "--show-current") == "feat/happy"
prompt = (runs / "feat-happy" / "prompt.md").read_text()
assert prompt.startswith("Do happy") and '"issue": "BPH-1"' in prompt
calls = [json.loads(line) for line in Path(os.environ["LOG"]).read_text().splitlines()]
creates = [c for c in calls if c[:2] == ["worktree", "create"]]
assert len(creates) == 1 and creates[0][creates[0].index("--branch") + 1] == "feat/happy"
# Dispatch waited out the fresh pane's shell start-up before worker-start ran.
assert sum(c[:2] == ["pane", "process-info"] for c in calls) >= 4
exclude = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "info" / "exclude"
assert s["local_excludes"] == [f"{exclude}: /.serena/"], s["local_excludes"]
# A run id is used once.
wb("dispatch", "--repo", str(repo), "--branch", "feat/happy", "--id", "feat-happy", "--task", "x", "--", "true", code=1)

# Status joins Herdr's live agent state; finish refuses a live worker.
rows = json.loads(wb("status", "--json", code=0).stdout)
assert [(r["run_id"], r["agent"]) for r in rows] == [("feat-happy", "working")], rows
assert "feat-happy" in wb("status", code=0).stdout
before = state("feat-happy")
assert "working" in finish("feat-happy", code=1).stderr
set_status(s["pane_id"], "blocked")
assert "blocked" in finish("feat-happy", code=1).stderr
assert state("feat-happy")["phase"] == before["phase"] == "running"

# Exit: validated result, verified evidence, gate commands; no merge by default.
set_status(s["pane_id"], "done")
v = finish("feat-happy", code=0)
assert v["phase"] == "verified" and v["review"] == "skipped", v
assert v["error"] is None and any("blocked" in e["detail"] for e in v["events"]), v
assert v["outcome_kind"] == "result"
assert [i["verdict"] for i in v["verify"]["record"]["items"]] == ["ok", "ok"]
assert v["gate"][0]["exit_code"] == 0 and Path(v["worktree"]).is_dir()
assert (runs / "feat-happy" / "outcome.json").exists() and (runs / "feat-happy" / "verify.json").exists()

# Merge: serialized fast-forward, push opt-in, then verified worktree removal.
m = finish("feat-happy", "--push", code=0)
assert m["phase"] == "done", m
assert git(repo, "rev-parse", "main") == m["head"]
assert git(root / "main" / "origin.git", "rev-parse", "main") == m["head"]
assert not Path(m["worktree"]).exists() and m["removal"]["record"]["status"] == "removed"
assert wb("status", "--json", code=0).stdout.strip() == "[]"
assert json.loads(wb("status", "--json", "--all", code=0).stdout)[0]["agent"] == "exited"
# Runs recorded with the removed yield mapping still load.
legacy = state("feat-happy")
(runs / "feat-happy" / "state.json").write_text(json.dumps({**legacy, "yield": {"status": "done", "note": "Done."}}))
assert json.loads(wb("status", "--json", "--all", code=0).stdout)[0]["agent"] == "exited"
finish("feat-happy", code=1)  # done runs are final

# Failure preservation: every refusal keeps the run directory and the worktree.
for branch, scenario, phase, needle in [
    ("fix/silent", "silent", "outcome-invalid", "message.md"),
    ("fix/two", "two-blocks", "outcome-invalid", ""),
    ("fix/wrong-run", "wrong-run", "outcome-invalid", "assignment.run"),
    ("fix/mismatch", "mismatch", "gate-failed", "mismatch"),
    ("fix/dirty", "dirty", "gate-failed", "stray.txt"),
]:
    s = dispatch(repo, branch, scenario)
    set_status(s["pane_id"], "done")
    f = finish(branch.replace("/", "-"), "--merge", code=1)
    assert f["phase"] == phase and needle in f["error"], (branch, f)
    assert Path(f["worktree"]).is_dir() and not f["merge"] and f["removal"] is None
    assert git(repo, "rev-parse", "main") == m["head"]

# A failing gate command stops before merge.
s = dispatch(repo, "fix/gate", "happy", "--gate", "true", "--gate", "exit 7")
set_status(s["pane_id"], "done")
f = finish("fix-gate", "--merge", code=1)
assert f["phase"] == "gate-failed" and "exit 7" in f["error"] and len(f["gate"]) == 2

# Typed non-results are reported (exit 3), never merged.
s = dispatch(repo, "fix/decide", "decision")
set_status(s["pane_id"], "done")
f = finish("fix-decide", "--merge", code=3)
assert f["phase"] == "blocked" and f["outcome_kind"] == "blocked:decision"
assert "yield" not in f and Path(f["worktree"]).is_dir()

# The repository lock serializes merges: a held lock refuses after its timeout.
s = dispatch(repo, "feat/one", "one")
set_status(s["pane_id"], "done")
t = dispatch(repo, "feat/two", "two")
set_status(t["pane_id"], "done")
common = os.path.realpath(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir"))
lock = root / "state" / "workbench" / "locks" / ("merge-" + hashlib.sha256(common.encode()).hexdigest()[:16] + ".lock")
lock.parent.mkdir(parents=True, exist_ok=True)
with open(lock, "a+") as held:
    fcntl.flock(held, fcntl.LOCK_EX)
    r = finish("feat-one", "--merge", "--lock-timeout", "0.3", code=1)
    assert "lock busy" in r.stderr, r.stderr
    assert state("feat-one")["phase"] == "verified" and git(repo, "rev-parse", "main") == m["head"]
# Two concurrent merges of sibling branches: exactly one fast-forwards.
procs = [subprocess.Popen([workbench, "finish", i, "--merge", "--json"], stdout=subprocess.PIPE, text=True)
         for i in ("feat-one", "feat-two")]
results = [(p.wait(), json.loads(p.stdout.read())) for p in procs]
phases = sorted(r[1]["phase"] for r in results)
assert phases == ["done", "merge-refused"], results
refused = next(r[1] for r in results if r[1]["phase"] == "merge-refused")
assert "not a fast-forward" in refused["error"] and Path(refused["worktree"]).is_dir()

# A dirty or off-base main checkout refuses the merge.
s = dispatch(repo, "feat/three", "three")
set_status(s["pane_id"], "done")
(repo / "README").write_text("local edit\n")
f = finish("feat-three", "--merge", code=1)
assert f["phase"] == "merge-refused" and "uncommitted" in f["error"]
git(repo, "checkout", "--", "README")

# Abort: refuses a live worker, --stop terminates it, removal goes through the barrier.
s = dispatch(repo, "feat/abort", "happy")
assert "pass --stop" in wb("abort", "feat-abort", code=1).stderr
sleeper = subprocess.Popen(["sleep", "300"], start_new_session=True)
data = herdr_state()
data["panes"][s["pane_id"]]["pgid"] = sleeper.pid
Path(os.environ["STATE"]).write_text(json.dumps(data))
a = json.loads(wb("abort", "feat-abort", "--stop", "--json", code=0).stdout)
assert sleeper.wait(timeout=10) != 0 and a["phase"] == "aborted" and not Path(a["worktree"]).exists()
# Removal refuses dirty worktrees; the run stays aborted with the worktree preserved.
s = dispatch(repo, "feat/abort-dirty", "dirty")
set_status(s["pane_id"], "done")
r = wb("abort", "feat-abort-dirty", code=1)
assert "refused" in r.stderr and Path(s["worktree"]).is_dir() and state("feat-abort-dirty")["phase"] == "aborted"
k = json.loads(wb("abort", "fix-gate", "--keep-worktree", "--json", code=0).stdout)
assert k["phase"] == "aborted" and Path(k["worktree"]).is_dir()

# Dispatch failures are recorded and preserved.
data = herdr_state()
data["fail_create"] = True
Path(os.environ["STATE"]).write_text(json.dumps(data))
f = dispatch(repo, "feat/nocreate", "happy", code=1)
assert f["phase"] == "launch-failed" and "worktree create" in f["error"] and (runs / "feat-nocreate" / "task.json").exists()
data["fail_create"] = False
Path(os.environ["STATE"]).write_text(json.dumps(data))
f = json.loads(wb("dispatch", "--repo", str(repo), "--branch", "feat/exit", "--id", "feat-exit", "--task", "x",
                  "--json", "--timeout", "2", "--", "false", code=1).stdout)
assert f["phase"] == "launch-failed" and f["worker"]["record"]["status"] == "launch-failed" and Path(f["worktree"]).is_dir()
# The exclude is added once per repository, and the workers' .serena/ never blocked a gate.
assert exclude.read_text().count("/.serena/") == 1
assert state("feat-one")["local_excludes"] == []
wb("dispatch", "--branch", "x", code=2)
wb("dispatch", "--branch", "x", "--task", "t", "--prompt-file", "p", code=2)
wb("finish", "../escape", code=1)

shutil.rmtree(root, ignore_errors=True)
print("workbench fixtures passed")
