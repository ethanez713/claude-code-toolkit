# grok-pane

Claude Code mod: a pane that streams the Grok jobs this Claude session delegated through the `grok-handoff` MCP server — thoughts, messages and tool calls from Grok's own transcript, one tab per job, a two-press Cancel, and a diff size and summary once a job ends. It opens on its own when a job starts and closes when the last running job ends; `/grok` shows or hides it. Compact view keeps Grok's thinking to one line while it thinks and drops it once Grok acts or speaks; Verbose (`v`) keeps every thought.

Jobs are matched to the session by the `claude_socket` the MCP server stamps in each job's `meta.json`, so only this session's jobs appear.

Loads by living at `~/.claude/skills/grok-pane`; a link to this folder is enough. Tests: `claude plugin test .`; check: `claude plugin validate .`.
