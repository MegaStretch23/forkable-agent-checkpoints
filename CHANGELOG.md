# Changelog

## 1.1.0 — template edition (2026-10-10)
Packaged as a forkable GitHub template with a dual license, split out from the
1.0.0 Gumroad kit. Code changes vs. 1.0.0, each one closing a finding from
`REVIEW.md` in the original build:
- `tool_run_tests` catches `subprocess.TimeoutExpired` and records a
  `TIMEOUT: ...` result instead of raising and killing the session.
- `fork` validates its step argument against the source session's actual
  recorded steps and raises a clear `ForkStepError` (CLI: prints `error: ...`
  and exits 1) on a negative or out-of-range step, instead of an uncaught
  `IndexError` or a silent no-op fork.
- `tool_write_file` resolves the target path and rejects anything that would
  land outside the worktree, instead of writing wherever it's pointed.
- `selfcheck` grew three assertions that exercise all three fixes directly.

Not changed: the agent is still a deterministic scripted stand-in, not a
model (see README "Bringing your own model"); the checkpoint store is still a
separate bare repo, not the caller's own `.git`; the compare view is still a
static two-column HTML page. These are the same limits 1.0.0 disclosed, not
new ones.

## 1.0.0 (2026-09-29)
Initial build. See `scripts/brainstorm_builds/2026-09-29-build-forkable-checkpoints-for-agent-sessions/`
in the jarvis repo and the Gumroad listing at
https://vedovino.gumroad.com/l/forkable-agent-checkpoints?utm_source=github&utm_medium=readme&utm_campaign=forkable-agent-checkpoints ($19, one-time, no
license terms attached).
