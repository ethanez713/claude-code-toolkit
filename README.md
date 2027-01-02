# claude-code-toolkit

[![CI](https://github.com/ethanez713/claude-code-toolkit/actions/workflows/ci.yml/badge.svg)](https://github.com/ethanez713/claude-code-toolkit/actions/workflows/ci.yml)

**Guardrails and tooling for long, mostly unattended Claude Code sessions.** Hooks that
stop known failure modes before they happen, skills that fire by behaviour rather than by
name, and an MCP server that hands implementation to a second model on its own quota.

Each piece lives under `~/.claude/` and can be taken alone; the hooks and the status line
are wired in `settings.json`.

| Piece | What it does |
|---|---|
| [`hooks/plan_risk_gate.py`](hooks/plan_risk_gate.py) | `PreToolUse` gate on `ExitPlanMode`. A plan must open with a risk block (`Risk: routine.` or a `## ⚠ Critical decisions` list restating each high-risk decision the user already answered), so a plan approved unread is still safe. Fails open: a gate that cannot read the plan never traps the session. |
| [`hooks/write_tests_hook.py`](hooks/write_tests_hook.py) | `PreToolUse` gate on `Write\|Edit`: the first write to a test file in a session is refused with an instruction to load the `write-tests` skill and retry, so the skill fires by behaviour rather than by name. Every decision is logged for measurement. |
| [`hooks/pkill_guard_hook.py`](hooks/pkill_guard_hook.py) | `PreToolUse` gate on `Bash`: refuses a `pkill -f`/`pgrep -f` pattern that also matches the shell running it, which kills the tool call itself (exit 144). |
| [`hooks/turn_gate.py`](hooks/turn_gate.py) | Keeps parallel sessions from starving each other. `turn` hands one machine (and one phone) from project to project; the `PreToolUse` gate on `Bash` refuses commands from every other project, and `turn run -- CMD` holds a heavy job until nothing else runs and enough memory is free. Off until `turn start`. |
| [`hooks/worklog_name_gate.py`](hooks/worklog_name_gate.py) | `PreToolUse` gate on `Write\|Edit`: a worklog is named after the project directory, never the `-home-…` transcript slug, so one project's state never splits across two files. |
| [`statusline.py`](statusline.py) | Status line: model, effort, context use, and the 5-hour and 7-day rate-limit windows. |
| [`skills/grok-handoff/`](skills/grok-handoff/) | Hands settled implementation steps to Grok through a local MCP server. Jobs run in their own git worktrees, a quota-aware route decides when a handoff pays, a sandbox hides private paths, and [`scripts/report.py`](skills/grok-handoff/scripts/report.py) measures whether handoffs actually save Claude quota. |
| [`skills/grok-pane/`](skills/grok-pane/) | Claude Code mod that shows those Grok jobs live in a side pane: one tab per job with its messages and tool calls, a two-press Cancel, and the diff size at the end. Opens when a job starts and closes after the last one; `/grok` shows or hides it. |
| [`orchestrator/`](orchestrator/) + [`skills/orchestrator/`](skills/orchestrator/SKILL.md) | One board of what is waiting on me across every project and session, kept as issues in a private GitHub repo with a Project as the board, next to git state, plan gates and live sessions computed from the projects. Answer by commenting from a phone; writes are refused unless the repo and Project are both private. Contract: [`docs/design.md`](orchestrator/docs/design.md). |
| [`skills/self-improve/`](skills/self-improve/) | Buckets every tool error across all session transcripts by signature, fixes recurring ones with something the harness enforces (a hook, a wrapper, a tool change), and keeps each fix only if the failure rate per opportunity session halves. Also audits whether skills fire when their work comes up, and re-checks facts owned upstream. |
| [`check_remoteviews.py`](skills/android-smoketest/scripts/check_remoteviews.py) | Static check for Android widget layouts the launcher will refuse to inflate: faults that compile, launch and crash-scan clean. |
| [`scripts/check_identifiers.py`](scripts/check_identifiers.py) | Pre-commit guard that refuses a commit whose staged additions contain a machine-local identifier (username, email, or local project name), so personal details cannot be published by accident. The denylist stays outside the repo (`TOOLKIT_DENYLIST`, else `~/.claude/toolkit-local/denylist`); enable it locally with `git config core.hooksPath .githooks`. |
| Prompt-only skills | [`review`](skills/review/SKILL.md), [`write-tests`](skills/write-tests/SKILL.md), [`refine-spec`](skills/refine-spec/SKILL.md), [`orchestrator-bootstrap`](skills/orchestrator-bootstrap/SKILL.md), [`organize`](skills/organize/SKILL.md), [`test-drive`](skills/test-drive/SKILL.md), [`autopilot`](skills/autopilot/SKILL.md), [`create-skill`](skills/create-skill/SKILL.md). |

## Setup

Linux, Python 3.12, no packages to install. Link the pieces you want into `~/.claude`, so a
`git pull` updates them:

```sh
git clone https://github.com/ethanez713/claude-code-toolkit ~/claude-code-toolkit
mkdir -p ~/.claude/hooks ~/.claude/skills ~/.local/bin
ln -s ~/claude-code-toolkit/hooks/plan_risk_gate.py ~/.claude/hooks/
ln -s ~/claude-code-toolkit/statusline.py ~/.claude/
ln -s ~/claude-code-toolkit/skills/review ~/.claude/skills/
```

Skills are picked up from there. Hooks and the status line also need an entry in
`~/.claude/settings.json`; the table above gives each hook's matcher:

```json
{
  "statusLine": {"type": "command", "command": "python3 ~/.claude/statusline.py"},
  "hooks": {
    "PreToolUse": [
      {"matcher": "ExitPlanMode", "hooks": [
        {"type": "command", "command": "python3 ~/.claude/hooks/plan_risk_gate.py", "timeout": 5}
      ]}
    ]
  }
}
```

- **Grok handoff** needs the `grok` CLI, signed in. Link the skill, then run
  `python3 ~/.claude/skills/grok-handoff/server/doctor.py --install` and register the server:
  `claude mcp add --scope user grok -- python3 ~/.claude/skills/grok-handoff/server/grok_mcp.py`.
  List paths Grok must never read in `~/.claude/toolkit-local/grok-private-paths`, one per line.
- **Orchestrator** needs `gh` with the `project` scope, a private repo, and a private Project whose Status
  columns are listed in [`docs/design.md`](orchestrator/docs/design.md). Link
  `orchestrator/bin/orch` into `~/.local/bin`, link its skill, and copy
  `orchestrator/orch.example.toml` to `orchestrator/orch.toml` to set your project root, repo and Project.

## Screenshots

Real runs on dummy inputs.

<img src="docs/screenshots/plan-risk-gate.png" width="80%" alt="plan_risk_gate.py refusing and then allowing a plan">

**Plan gate.** A plan without its risk block is refused with exit 2, which Claude Code hands
back to the model as the reason. With the line added, `ExitPlanMode` goes through.

<img src="docs/screenshots/statusline.png" width="80%" alt="Status line at low and high usage">

**Status line.** Model and effort, context use, the 5-hour window with its reset time, and
the 7-day window. Colour appears only when context or the 5-hour window runs high.

<img src="docs/screenshots/check-remoteviews.png" width="80%" alt="check_remoteviews.py on a broken widget">

**RemoteViews check**, run on a deliberately broken widget. The three layout classes the
launcher would refuse to inflate fail the check, and a setter it cannot verify is flagged
for a manual look.

## Tests

Standard library only, Python 3.12:

```sh
(cd skills/grok-handoff && python3 -m unittest discover -s tests -t .)   # against a fake Grok
(cd hooks && python3 -m unittest discover)
(cd skills/self-improve/scripts && python3 -m unittest discover)
(cd orchestrator && python3 -m unittest discover -s tests)              # synthetic worklogs, no tmux
(cd skills/android-smoketest/scripts && python3 -m unittest discover)     # synthetic Android modules
(cd scripts && python3 -m unittest discover)                             # identifier guard, status line
```

## License

MIT, see [LICENSE](LICENSE).
