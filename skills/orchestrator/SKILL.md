---
name: orchestrator
description: Show what is waiting on the user across every project and session, closed ones included, log their answers, and offer to restart the work. Use when asked "what's waiting on me", "what needs my attention", "what should I look at", "what's blocked on me", "where do things stand across projects", when the user answers an item from the board, or /orchestrator. For resuming one project's own plan, use `orchestrator-bootstrap`.
---

# Orchestrator

`orch` (`~/claude-code-toolkit/orchestrator`) shows one board: items are issues in a private GitHub
repo, and git state, plan gates, runnable work and live sessions are computed from the projects. Change it
through its commands. Contract: `docs/design.md` there. The user is often on their phone: one screen, no preamble.

## Show

1. Run `orch`. If it lists session endings to review, run `orch sweep`, read each ending, and either
   `orch add` an item for a real ask or `orch sweep --ack <session>`. Rerun `orch`.
2. Show the board with its `#` numbers. Lead with Right now, then Decide, since those clear fastest. Say
   when an item looks stale because git or the plan contradicts it, and `orch done` it once confirmed.
3. An item with an id ending in four hex digits instead of a `#` number is a leftover worklog line: `orch import` moves it.
4. Read a project's plan or worklog only to answer a question about an item.

## Log answers

The user may already have answered by commenting on the issue; those show under Answered. In chat, answers
arrive freeform and numbered, often several at once ("12 drop it, 31 passed"). For each:

- `orch answer <number> "<the user's words>"`.
- "Later" or a date: `orch snooze`. "No longer applies": `orch done`.
- Anything you write on an item yourself is `orch note`, which also puts an answered item back to waiting.
  A plain comment counts as the user's answer.
- Record a gate as passed only if the user said so.

Logging never starts anything.

## Offer the kick-off

After logging, make one offer, one line per project with answers, naming what would happen:

```
notes-app: idle T3 thread "Widget fixes" → send
camera: no thread → launch one
planner: thread is working → send, queued
```

Find threads with `t3_thread_list`. Nothing starts without a yes, and the user may take a subset. On a yes,
use `t3_thread_send`, or `t3_thread_launch` in that project, with this text unless the user said otherwise:

> Run `orch project <name>`. Apply each answer, close it with `orch done`, then proceed with the plan.

Link the item to the thread that takes it with `link_issue` and the issue's URL. Without T3 tools, tell the user
which project to open instead. Report what was sent where. The work happens in the project's session, not here.

## Drive an item yourself

Only when the user asks this session to clear items itself. Prefix every `aconnect` call with
`ACONNECT_PROJECT=orchestrator`, because a phone reserved for named projects admits this session only
under that name. Filter a phone browser's DevTools `/json` listing to the app's own origin before printing it,
since the unfiltered list exposes every tab the user has open. Leave a gate open, with your evidence in an `orch note`;
it passes only on the user's word.
