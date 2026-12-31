"""Shared names and thresholds for the handoff measurement report."""

DOT = "·"
HANDOFF_TOOL = "mcp__grok__run"
FINISH_TOOL = "mcp__grok__finish"
REVIEW_TURN_CAP = 15
HANDOFF_WINDOW_S = 120
COMMIT_MATCH_S = 600
CLAUDE_CAPTURE_MAX_S = 600
MIN_CLAUDE_PAIRS = 3
MIN_GROK_ROUNDS = 3
VERDICT_MIN_N = 5
BREAK_EVEN_MIN_BASELINE = 20
BREAK_EVEN_MIN_JOBS = 10
SAME_REPO_BASELINE = 5
SIZE_BAND = 2.0
RESULT_TEXT_CAP = 8000
TOOL_RESULT_CAP = 20000

BASH_TOOLS = {"bash", "shell"}

SEPARATORS = {"&&", "||", ";", "|", "&"}
