# Clients

`icm-core integrate CLIENT` prints the changes; add `--home DIR --write` to apply
them under `DIR`. Nothing is written without an explicit `--home`.

## Claude Code

Adds a `UserPromptSubmit` group to `~/.claude/settings.json` that runs
`icm-core hook claude-code --library LIB`. Register the MCP server with the printed
`claude mcp add --scope user icm-core -- ...` command.

## Codex

Adds a `UserPromptSubmit` group to `~/.codex/hooks.json` (timeout 4 s) and an
`[mcp_servers.icm-core]` table to `~/.codex/config.toml`. Codex asks you to trust
each hook with `/hooks` before it runs.

## Antigravity CLI

Adds an `icm-core-preroute` group with a `PreInvocation` hook to
`~/.gemini/config/hooks.json`. Only the first invocation of a turn is routed;
the context is injected as a system message.

## T3 Code

Prints the stdio server definition to register in the T3 environment. T3 sessions
that use the Codex or Claude providers also receive the hook of that provider.

## What the hook sends

Only the selected sections and their parent rules, after the marker line. They join
the request the client sends to its model provider. Private prefixes are excluded
before ranking. The hook never reads transcripts and never writes.

## Checks

* `scripts/check_clients.py`: real Codex and Claude Code discover the MCP server in
  throwaway profiles (optionally the MCP Python SDK with `ICM_MCP_SDK_PYTHON`).
* `scripts/check_hook_clients.py claude`: Claude Code sends the context in its first
  model request to a fake local API. No model is called.
* The Codex hook needs interactive trust (`/hooks`), so its injection is checked by
  the JSON contract tests, not by a real Codex session.
