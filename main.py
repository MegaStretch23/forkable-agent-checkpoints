# /// script
# requires-python = ">=3.11"
# dependencies = ["dulwich>=0.22"]
# ///
"""Forkable checkpoints for agent sessions (template edition).

Wraps an agent loop; after EVERY tool call the working tree is committed to a
hidden git ref (refs/checkpoints/<session>/<step>) in a bare git store written
with dulwich (pure-Python git objects -- no git CLI). `fork` restores any
step's snapshot into a fresh worktree and re-runs the agent from there with an
edited instruction; `compare` renders both branches' test outcomes side by side
into compare.json + a static timeline.html (no server, no port).

The agent is a deterministic scripted policy (no paid API in this template):
its plan is derived from the instruction text, so editing the instruction
changes behaviour the same way it would for a model. Swap `scripted_agent`
for a real model call to go live -- see README.md "Bringing your own model".

Template edition changes vs the v1.0 Gumroad kit (see CHANGELOG.md):
  - tool_run_tests no longer crashes the session on a hanging test suite;
    a timeout is recorded as a TIMEOUT result instead of raising.
  - fork validates its step argument (must be a real, non-negative step of
    the source session) instead of raising IndexError or silently no-op'ing.
  - tool_write_file rejects any path that would resolve outside the worktree.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from dulwich.objects import Blob, Commit, Tree
from dulwich.repo import Repo

HERE = Path(__file__).resolve().parent
RUNS = HERE / "runs"
FIXTURE = HERE / "fixture"
SKIP = {"__pycache__", ".git"}

# ---------------------------------------------------------------- git store


def open_store(root: Path) -> Repo:
    store = root / "store.git"
    if (store / "HEAD").exists():
        return Repo(str(store))
    return Repo.init_bare(str(store), mkdir=True)


def _tree_for(repo: Repo, d: Path) -> bytes:
    tree = Tree()
    for p in sorted(d.iterdir(), key=lambda x: x.name):
        if p.name in SKIP:
            continue
        if p.is_dir():
            tree.add(p.name.encode(), 0o040000, _tree_for(repo, p))
        else:
            blob = Blob.from_string(p.read_bytes())
            repo.object_store.add_object(blob)
            tree.add(p.name.encode(), 0o100644, blob.id)
    repo.object_store.add_object(tree)
    return tree.id


def snapshot(repo: Repo, work: Path, parent: bytes | None, message: str, step: int) -> bytes:
    c = Commit()
    c.tree = _tree_for(repo, work)
    c.parents = [parent] if parent else []
    c.author = c.committer = b"checkpoint-harness <harness@localhost>"
    # deterministic timestamps -> identical snapshots give identical commit ids
    c.author_time = c.commit_time = 1_790_000_000 + step
    c.author_timezone = c.commit_timezone = 0
    c.encoding = b"UTF-8"
    c.message = message.encode()
    repo.object_store.add_object(c)
    return c.id


def restore(repo: Repo, commit_id: bytes, work: Path) -> None:
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    def walk(tree_id: bytes, dest: Path) -> None:
        for entry in repo[tree_id].items():
            target = dest / entry.path.decode()
            if entry.mode == 0o040000:
                target.mkdir()
                walk(entry.sha, target)
            else:
                target.write_bytes(repo[entry.sha].data)

    walk(repo[commit_id].tree, work)


def tree_digest(work: Path) -> dict[str, str]:
    out = {}
    for p in sorted(work.rglob("*")):
        if p.is_file() and not SKIP & set(p.relative_to(work).parts):
            out[p.relative_to(work).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    return out


def ref_name(session: str, step: int) -> bytes:
    return f"refs/checkpoints/{session}/{step:04d}".encode()


# ---------------------------------------------------------------- tools + agent


def tool_write_file(work: Path, path: str, content: str) -> str:
    work = work.resolve()
    f = (work / path).resolve()
    if f != work and work not in f.parents:
        raise ValueError(f"write_file path escapes the worktree: {path!r}")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(content, encoding="utf-8")
    return f"wrote {path} ({len(content)} bytes)"


def tool_run_tests(work: Path) -> str:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    try:
        r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", ".", "-p", "test_*.py"],
                           cwd=work, capture_output=True, text=True, env=env, timeout=60)
    except subprocess.TimeoutExpired:
        return "TIMEOUT: test run exceeded 60s"
    tail = (r.stderr.strip().splitlines() or ["?"])[-1]
    return f"{'PASS' if r.returncode == 0 else 'FAIL'}: {tail}"


TOOLS = {"write_file": tool_write_file, "run_tests": tool_run_tests}


def scripted_agent(instruction: str) -> list[dict]:
    """Stand-in for a model: a plan derived from the instruction text.
    'using <op>' picks the operator the agent implements add() with."""
    m = re.search(r"using\s+'?([+\-*])'?", instruction)
    op = m.group(1) if m else "+"
    return [
        {"tool": "write_file", "args": {"path": "test_calc.py", "content":
            "import unittest\nfrom calc import add\n\n\nclass T(unittest.TestCase):\n"
            "    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n"
            "        self.assertEqual(add(-1, 1), 0)\n"}},
        {"tool": "run_tests", "args": {}},
        {"tool": "write_file", "args": {"path": "calc.py", "content":
            f"def add(a, b):\n    return a {op} b\n"}},
        {"tool": "run_tests", "args": {}},
    ]


# ---------------------------------------------------------------- harness


class ForkStepError(ValueError):
    pass


def run_session(root: Path, session: str, instruction: str, *, seed: Path | None = None,
                fork_from: str | None = None, fork_step: int | None = None) -> dict:
    repo = open_store(root)
    work = root / "work" / session
    steps: list[dict] = []
    if fork_from is not None:
        base_path = root / f"{fork_from}.timeline.json"
        if not base_path.exists():
            raise ForkStepError(f"no session {fork_from!r} to fork from (run it first)")
        base = json.loads(base_path.read_text(encoding="utf-8"))
        available = [s["step"] for s in base["steps"]]
        if fork_step is None or fork_step < 0 or fork_step not in available:
            raise ForkStepError(
                f"fork step {fork_step!r} is not a recorded step of {fork_from!r} "
                f"(available: {min(available)}..{max(available)})")
        kept = [s for s in base["steps"] if s["step"] <= fork_step]
        parent = kept[-1]["commit"].encode()
        restore(repo, parent, work)
        assert tree_digest(work) == kept[-1]["files"], "restore mismatch"
        steps = [dict(s, inherited=True) for s in kept]
        for s in steps:  # the fork shares history: its refs point at the same commits
            repo.refs[ref_name(session, s["step"])] = s["commit"].encode()
        start = fork_step + 1
    else:
        if work.exists():
            shutil.rmtree(work)
        shutil.copytree(seed or FIXTURE, work, ignore=shutil.ignore_patterns(*SKIP))
        parent = snapshot(repo, work, None, "step 0: seed", 0)
        repo.refs[ref_name(session, 0)] = parent
        steps.append({"step": 0, "tool": "seed", "args": {}, "result": "seeded worktree",
                      "commit": parent.decode(), "files": tree_digest(work), "inherited": False})
        start = 1

    plan = scripted_agent(instruction)
    for i, call in enumerate(plan[start - 1:], start=start):
        result = TOOLS[call["tool"]](work, **call["args"])
        msg = json.dumps({"step": i, "tool": call["tool"], "args": call["args"], "result": result})
        parent = snapshot(repo, work, parent, msg, i)
        repo.refs[ref_name(session, i)] = parent
        steps.append({"step": i, "tool": call["tool"], "args": call["args"], "result": result,
                      "commit": parent.decode(), "files": tree_digest(work), "inherited": False})

    tests = [s for s in steps if s["tool"] == "run_tests"]
    timeline = {"session": session, "instruction": instruction, "fork_from": fork_from,
                "fork_step": fork_step, "steps": steps,
                "outcome": tests[-1]["result"] if tests else "no tests run"}
    (root / f"{session}.timeline.json").write_text(json.dumps(timeline, indent=2), encoding="utf-8")
    return timeline


def compare(root: Path, a: str, b: str) -> dict:
    ta, tb = (json.loads((root / f"{s}.timeline.json").read_text(encoding="utf-8")) for s in (a, b))
    cmp = {"a": {"session": a, "instruction": ta["instruction"], "outcome": ta["outcome"]},
           "b": {"session": b, "instruction": tb["instruction"], "outcome": tb["outcome"]},
           "fork_step": tb.get("fork_step")}
    (root / "compare.json").write_text(json.dumps(cmp, indent=2), encoding="utf-8")

    def col(t: dict) -> str:
        rows = "".join(
            f"<li class='{'inh' if s['inherited'] else 'own'}'><b>#{s['step']}</b> {html.escape(s['tool'])} "
            f"<code>{s['commit'][:10]}</code><br><small>{html.escape(s['result'])}</small></li>"
            for s in t["steps"])
        return (f"<div class='col'><h2>{html.escape(t['session'])}</h2>"
                f"<p><i>{html.escape(t['instruction'])}</i></p><ol>{rows}</ol>"
                f"<p class='out'>{html.escape(t['outcome'])}</p></div>")

    page = ("<!doctype html><meta charset='utf-8'><title>checkpoint timeline</title><style>"
            "body{font-family:sans-serif;display:flex;gap:2em}.col{flex:1}li{margin:.4em 0}"
            ".inh{color:#888}.out{font-weight:bold}</style>" + col(ta) + col(tb))
    (root / "timeline.html").write_text(page, encoding="utf-8")
    return cmp


def demo(root: Path) -> tuple[dict, dict, dict]:
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    a = run_session(root, "main", "implement add(a, b) in calc.py using '-'")
    b = run_session(root, "fork1", "implement add(a, b) in calc.py using '+'",
                    fork_from="main", fork_step=2)
    return a, b, compare(root, "main", "fork1")


# ---------------------------------------------------------------- selfcheck


def selfcheck() -> None:
    root = RUNS / "selfcheck"
    demo(root)
    # re-read every artifact from disk; trust nothing held in memory
    ta = json.loads((root / "main.timeline.json").read_text(encoding="utf-8"))
    tb = json.loads((root / "fork1.timeline.json").read_text(encoding="utf-8"))
    cmp = json.loads((root / "compare.json").read_text(encoding="utf-8"))
    repo = Repo(str(root / "store.git"))

    assert [s["step"] for s in ta["steps"]] == [0, 1, 2, 3, 4], ta["steps"]
    for t in (ta, tb):
        for s in t["steps"]:  # one hidden ref per step, pointing at the recorded commit
            assert repo.refs[ref_name(t["session"], s["step"])].decode() == s["commit"]
    # every tool call produced a distinct commit chained to the previous one
    for prev, cur in zip(ta["steps"], ta["steps"][1:]):
        assert repo[cur["commit"].encode()].parents == [prev["commit"].encode()]
    # the snapshots really hold the files: restore each and compare against the recorded digest
    probe = root / "probe"
    for s in ta["steps"] + tb["steps"]:
        restore(repo, s["commit"].encode(), probe)
        assert tree_digest(probe) == s["files"], f"snapshot {s['step']} mismatch"
    restore(repo, ta["steps"][3]["commit"].encode(), probe)
    assert "a - b" in (probe / "calc.py").read_text(encoding="utf-8")
    shutil.rmtree(probe)
    # fork shares steps 0..2 with main, diverges after
    assert [s["commit"] for s in tb["steps"][:3]] == [s["commit"] for s in ta["steps"][:3]]
    assert all(s["inherited"] for s in tb["steps"][:3]) and not tb["steps"][3]["inherited"]
    assert tb["steps"][3]["commit"] != ta["steps"][3]["commit"]
    assert repo[tb["steps"][3]["commit"].encode()].parents == [ta["steps"][2]["commit"].encode()]
    assert "a + b" in (root / "work" / "fork1" / "calc.py").read_text(encoding="utf-8")
    # step 2 ran the tests before calc.py existed -> FAIL; outcomes differ at the end
    assert ta["steps"][2]["result"].startswith("FAIL")
    assert cmp["a"]["outcome"].startswith("FAIL") and cmp["b"]["outcome"].startswith("PASS"), cmp
    page = (root / "timeline.html").read_text(encoding="utf-8")
    assert "main" in page and "fork1" in page and ta["steps"][4]["commit"][:10] in page

    # template-edition hardening: fork-step validation and path containment
    try:
        run_session(root, "bad-fork", "x", fork_from="main", fork_step=99)
    except ForkStepError:
        pass
    else:
        raise AssertionError("fork with an out-of-range step should have raised ForkStepError")
    try:
        run_session(root, "bad-fork2", "x", fork_from="main", fork_step=-1)
    except ForkStepError:
        pass
    else:
        raise AssertionError("fork with a negative step should have raised ForkStepError")
    try:
        tool_write_file(root / "work" / "main", "../../escape.txt", "x")
    except ValueError:
        pass
    else:
        raise AssertionError("write_file should reject a path that escapes the worktree")

    print(f"selfcheck OK: main={cmp['a']['outcome']!r} fork1={cmp['b']['outcome']!r} "
          f"(fork-step validation + path containment checked)")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--selfcheck", action="store_true")
    ap.add_argument("--root", type=Path, default=RUNS / "demo")
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run"); r.add_argument("session"); r.add_argument("instruction")
    r.add_argument("--seed", type=Path, help="directory to seed the worktree from (default: fixture/)")
    f = sub.add_parser("fork"); f.add_argument("source"); f.add_argument("step", type=int)
    f.add_argument("session"); f.add_argument("instruction")
    c = sub.add_parser("compare"); c.add_argument("a"); c.add_argument("b")
    args = ap.parse_args()

    if args.selfcheck:
        selfcheck(); return 0
    root = args.root; root.mkdir(parents=True, exist_ok=True)
    try:
        if args.cmd == "run":
            t = run_session(root, args.session, args.instruction, seed=args.seed)
        elif args.cmd == "fork":
            t = run_session(root, args.session, args.instruction, fork_from=args.source, fork_step=args.step)
        elif args.cmd == "compare":
            print(json.dumps(compare(root, args.a, args.b), indent=2)); return 0
        else:
            a, b, cmp = demo(root)
            print(json.dumps(cmp, indent=2)); print(f"timeline: {root / 'timeline.html'}"); return 0
    except ForkStepError as e:
        print(f"error: {e}", file=sys.stderr); return 1
    for s in t["steps"]:
        print(f"#{s['step']} {s['tool']:<10} {s['commit'][:10]} {'(inherited) ' if s['inherited'] else ''}{s['result']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
