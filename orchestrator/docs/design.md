# Orchestrator design

One place that says what is waiting on the user, across every project and session, including
sessions that have closed. Readable and answerable from a phone.

## Principles

- **One copy of each fact.** What waits on the user lives only as an item in the store. What a
  project already states (git, plan gates, runnable steps, live sessions) is computed on each scan and
  never filed as an item, because the copy would go stale.
- **Local and private.** The store is `~/.local/share/orch/items.json`, outside every repo so neither a push
  nor `git clean` can reach it. Text containing a key is refused, because agents read items into transcripts.
  `STATUS.md` and `state/` stay gitignored.
- **No LLM in the scanner.** It is deterministic and stdlib-only, cheap enough to run from a tmux
  status line. Judgement lives in the `orchestrator` skill.
- **Answering and acting are separate.** Answering only writes to the item. Starting
  an agent is a distinct step the user approves.

## Items

`store.py` holds the fields. Numbers are never reused, and closed items stay in the file so closing can be undone.
Writes take a file lock, since many sessions write at once. A file that cannot be read stops every command
instead of counting as empty; the last 14 days' copies are in `daily/` beside it.

| Kind | Meaning | Column |
|---|---|---|
| `decide` | A choice answerable in chat | Decide |
| `check` | A short test the user performs now | Check |
| `event` | Can only happen during real use (next shop, next cook) | Next real use |
| `soak` | Runs in the background over days, then gets judged | Over days |
| `desk` | Admin at the computer (push, revoke, restart) | Desk |
| `backlog` | A known flaw nobody is waiting on; counted, not listed | Backlog |

`where` is `anywhere`, `phone`, `desk`, or a device name.

**Every item can be answered from its own text.** It opens with a tag naming the effort, `[Yes/no · 1 min]`
or `[Try on phone · 5 min]`, which `effort.py` turns into the group and order the panel shows. `recommend` and
`options` become one-press answers; they are read from the prose when not given, and never from a conditional
recommendation.

**The user's words since the last agent note are the answer.** A note puts the item back to waiting. The user
can also ask a question back, which an agent answers with a note.

## Sources the board reads

1. **Items**, per above. Also leftover `- [?]` and `- [a]` worklog lines, which `orch import` moves to
   the store, along with open steps under a heading containing `findings` or `reported, not fixed`.
2. **Plan index gates.** `docs/plans/README.md` table rows whose last cell (status) names an open
   gate: `GATE <id>` or `GATE-<id>`, unless the word after the id is `passed` or `accepted` or the
   cell starts with `DONE` or `CLOSED`, since a finished row may name a later gate. A bare `GATE:`
   is an open gate with id `row-<#>`. Kind
   `check`, where `phone`, text from the row's phase and outcome cells, id `<project>#<gate id>`.
   An item with that gate replaces the row, which is how a gate gets a richer kind or
   text. Answering a gate row files such an item. Marking a gate passed is the picking-up
   agent's job, on the user's report.
3. **Git state** of each project: uncommitted files or unpushed commits become derived `desk` items
   (`<project>#git-dirty`, `<project>#git-ahead`), unless a session in that project is busy.
4. **Live sessions**: `claude agents --json` is liveness, joined by pid to
   `~/.claude/sessions/<pid>.json` for pane and `waitingFor`. Those files alone are not liveness:
   they outlive their process. Pane refs resolve to a tmux socket through
   `~/.claude/autoresume/panes/`, whose files are `socket<TAB>session<TAB>pane<TAB>cwd`. When the
   listing fails, the board says `live sessions: unknown` in its footer, and `route`, `deliver` and
   `open` refuse: treating it as "none live" would start a second session in the same tree.
5. **Runnable work**: plan index rows with status `TODO` or `IN PROGRESS` whose `needs` cell names
   no unfinished row and no open gate; worklog `[ ]` and `[>]` lines whose `needs:` steps are all
   `[x]`, in worklogs changed within `runnable_days`, and not under a heading containing `findings`
   or `reported, not fixed` (those count as backlog). Lines mentioning `GATE` or `held` are not
   runnable. A project with a busy session lists no runnable work, and the session shows under
   Running.

Worklog stems map to projects by: strip the home directory's encoded prefix (`-home-<user>-`); try the stem as a directory under
the root; try it with `-` and `_` swapped; then the `aliases` table in `orch.toml`. A stem that
resolves to nothing is listed in the board footer as an orphan and its markers still show.

## The board

`orch` prints the board and writes `STATUS.md` and `state/board.json`. Sections, skipping empty ones:
Right now (a live session with `status: waiting`) · Decide · Check · Next real use · Over days · Desk
· Answered, awaiting pick-up · Runnable · Running · Session endings to review. Footer: snoozed count,
backlog count, orphan worklogs.

Stored items are named by their number, which never changes; computed items by an id such as `<project>#git-dirty`.
Age is from `since`, else the first scan that saw the id.

## Commands

| Command | Effect |
|---|---|
| `orch` / `orch scan` | Board, as above |
| `orch count` | `⚑ N orch`, the number of waiting items, empty when none; recounts only if the last count is over `count_ttl_seconds` old; never fails loudly, it runs in the tmux status line |
| `orch add <project> <kind> <where> "<text>" [--unblocks X] [--gate G] [--recommend A] [--option A --option B]` | File an item |
| `orch answer <ref> "<text>"` | Record the user's words |
| `orch note <ref> "<text>"` | Record an agent's words |
| `orch project <name>` | Everything open for one project, answers first; what an agent reads on starting |
| `orch import [--dry-run]` | Move leftover worklog lines to the store |
| `orch snooze <ref> <YYYY-MM-DD or Nd>` | Hide the item until that date |
| `orch done <ref>` | Close an item that is finished or no longer applies |
| `orch open <ref or project>` | Focus the project's live tmux window, else open a new one continuing its latest session |
| `orch route <ref or project> [--json]` | The facts and recommended action below |
| `orch deliver <project> "<text>" [--reset none\|clear\|compact] [--dry-run]` | Type the text into the live session, or start a new one |
| `orch wake <project>` | Unfreeze the live session if a power saver froze it |
| `orch api` | One JSON request on stdin, one JSON reply on stdout (`api.py`); what the Orca panel uses |
| `orch sweep [--json]` / `orch sweep --ack <session prefix>` | List or dismiss unreviewed session endings |

## Sweep

Asks that reach only the chat are caught after the fact. A project's latest top-level transcript is a
candidate when its last assistant text, in the final 600 characters, has a `?` or a phrase asking for
the user (`needs you`, `your call`, `your check`, `want me to`, `let me know`), and no user message
follows it. It is dropped when acknowledged, when older than `sweep_days`, when it belongs to this
project, or when one of the project's items changed after the session ended. A regex
both over- and under-matches, so a candidate is only a prompt for the skill to read the ending and
either `orch add` an item or `orch sweep --ack` it.

## Delivery through tmux

`route`, `deliver`, `wake` and `open` serve `turn watch` (`hooks/turn_gate.py`) and nothing else here.
Answers reach a project through `orch project`, or a T3 thread the user agreed to start.

Route prefers a live session, because it may hold context a fresh one would rebuild. Among several,
idle beats busy, then most recently updated. The recommendation:

| Situation | Action |
|---|---|
| Live, idle, context under `reset_context_pct` | `send` |
| Live, idle, at or over it, worklog has no `[>]` line and tree is clean | `clear`, then send: nothing is lost that isn't on disk |
| Live, idle, at or over it, otherwise | `compact`, then send |
| Live, busy | `wait` |
| Live, `status: waiting` | `attend`: a dialog in that session needs the user first |
| Live, no tmux pane | `unreachable`: it can't be typed into, and a second session risks competing edits |
| None live | `new`: a window running the autoresume wrapper with the text as its prompt |

Delivery types into the pane with tmux, as `claude-autoresume` does. Cross-session messages are not
usable: receivers treat them as information rather than instructions and may hold them for approval.

Delivery must never destroy the user's typing. Immediately before each step it re-reads the session's
status and the pane's input box, and refuses unless the status is idle and the box is empty. Text
drawn dim (SGR 2 in `capture-pane -e`) is a placeholder or suggestion and counts as empty. An unreadable box is refused too, which also covers open
dialogs. The box is the text between the last two full-width rule lines, less the `❯` prompt. Context
comes from the same capture, `Ctx N%` in the status line; unknown context is treated as under the
threshold.

The send is: type literally, wait 0.5 s, Enter, wait 0.8 s; if the text is still in the box, Enter once
more, since the command popup can eat the first. Text is collapsed to one line and leading `/`, `!`,
`&` and `-` are stripped, so a prompt can never run as a slash command, a shell line or a launcher flag. After `/clear` or `/compact` it polls for idle before
sending, by pid because `/clear` changes the session id: up to 30 s for clear, 600 s for compact.
Success is the session reaching busy within 15 s; otherwise it reports failure and sends nothing more.

## The Orca panel

`orca-plugin/` is where the user answers items without a session: a sidebar panel and a status bar count. Its
worker runs on the Orca host, which is Windows here, and makes one `orch api` call per action through `wsl.exe`.

- **Grouped by what answering takes**: from here, only you know, phone, computer, next real use; quickest first.
  The same items can be grouped by project.
- **The screen belongs to the text.** An item shows its full wording, cut only past `PREVIEW_MAX` and then at the
  end of a sentence. Its controls appear when it is selected, one item at a time, and sending an answer selects
  the next one.
- **One press for the expected answer, words for anything else.** Typed words go along with the button pressed.
  A reported problem needs words, because "it failed" alone gives an agent nothing to act on.
- **An answered item stays where it was, with Undo,** until the board reloads, so a run of answers never
  scrolls out from under the user.
- **Asking back is an answer too.** It goes to the project's next session, which replies with `orch note`.
- **Work starts only on a press of Start Claude,** in the Sent tab, per project. It adds the project to Orca if it
  is missing. When a session is already open there it names it and wants a second press, because two sessions in
  one folder overwrite each other's edits.
- **The background refresh never starts WSL.** Only opening the panel or pressing a button may.

Test with `orca plugin test` and `orca plugin check` in that folder. To call the worker in the real app, `dev load` a copy
on a Windows drive: a worker cannot load from a WSL path. Orca keeps its own copy of an installed
plugin, so a change reaches the app only by installing the folder again, which asks for approval.

## Configuration

`orch.toml`, gitignored, else the committed `orch.example.toml`: `root` (project parent), `exclude` (directories that are not projects),
`parked` (projects whose items stay off the board while nobody works on them; the footer names them), `aliases`
(worklog stem to directory), `no_git_check` (projects whose git state is noise), `runnable_days`,
`sweep_days`, `count_ttl_seconds`, `reset_context_pct`, `wrapper` (autoresume launcher),
`tmux_session`, `default_socket`.
