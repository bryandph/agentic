"""External commands. Sibling Workbench tools come from baked store paths."""

from __future__ import annotations

import json
import os
import subprocess
from typing import Any, Optional

from .models import Step
from .store import Refusal

CAP = 16384


def tool(name: str) -> str:
    """Baked sibling path; never a same-named executable from PATH."""
    value = os.environ.get("WORKBENCH_" + name)
    if not value:
        raise Refusal(f"WORKBENCH_{name} is not configured; run the packaged workbench")
    return value


def bounded(text: str) -> str:
    return text if len(text) <= CAP else "…" + text[-(CAP - 1):]


def run(argv: list[str], *, cwd: Optional[str] = None, timeout: Optional[float] = None,
        parse: bool = False, input: Optional[str] = None) -> Step:
    try:
        result = subprocess.run(argv, cwd=cwd, capture_output=True, text=True,
                                timeout=timeout, input=input)
        code, out, err = result.returncode, result.stdout, result.stderr
    except subprocess.TimeoutExpired as error:
        code, out, err = 124, "", f"timeout after {error.timeout}s"
    except OSError as error:
        code, out, err = 127, "", str(error)
    record = None
    if parse:
        try:
            record = json.loads(out)
        except ValueError:
            record = None
    return Step(argv=argv, exit_code=code, stdout=bounded(out), stderr=bounded(err), record=record)


def herdr(*args: str, timeout: float = 30) -> dict[str, Any]:
    step = run(["herdr", *args], timeout=timeout, parse=True)
    if step.exit_code or not isinstance(step.record, dict) or not isinstance(step.record.get("result"), dict):
        raise Refusal(f"herdr {' '.join(args[:2])} failed: {(step.stderr or step.stdout).strip()[:500]}")
    return step.record["result"]


def agents() -> Optional[dict[str, dict[str, Any]]]:
    """Herdr agents by pane id; None when Herdr cannot be queried."""
    try:
        listing = herdr("agent", "list", timeout=10).get("agents", [])
    except Refusal:
        return None
    return {a.get("pane_id"): a for a in listing if isinstance(a, dict)}


def git(cwd: str, *args: str, check: bool = True) -> str:
    step = run(["git", "-C", cwd, *args], timeout=120)
    if check and step.exit_code:
        raise Refusal(f"git {' '.join(args)} failed: {step.stderr.strip()[:500]}")
    return step.stdout.strip()
