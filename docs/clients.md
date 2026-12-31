# Clients

`icm-core integrate CLIENT` prints the changes; add `--home DIR --write` to apply
them under `DIR`. Nothing is written without an explicit `--home`.

First run a CLI request for the same library and state directory
([quickstart](../README.md#quickstart)). The three MCP tools and four hooks
check sources on each request. When they detect an edit, they refresh a
private copy in memory. Restart persistent clients after profile changes.
See [automatic updates](library.md#automatic-updates) for access changes
and recovery. Review client trust prompts yourself.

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

## Hermes Agent

`icm-core integrate hermes` only prints configuration, even with `--write` (it still
requires an explicit `--home` with `--write` and never writes YAML). It prints:

* a `mcp_servers.icm-core` block (`command` and `args`) for `~/.hermes/config.yaml`,
  and the equivalent `hermes mcp add icm-core --command ... --args ...` command
  (`--args` stays last because Hermes parses it with `argparse.REMAINDER`);
* separately, an optional `hooks.pre_llm_call` entry (`command` string and integer
  `timeout`) for `icm-core hook hermes`.

```sh
icm-core init my-library --example
icm-core --library my-library index
icm-core --library my-library integrate hermes
# add the printed icm-core entry under an existing mcp_servers block in ~/.hermes/config.yaml
# (or run the printed `hermes mcp add ...` command), approve manually, then test:
hermes mcp test icm-core
icm-core --library my-library doctor --home "$HOME"
```

To print a single YAML fragment without instructions or shell commands, choose
one of the following. Both commands leave your profile untouched.

```sh
icm-core --library my-library integrate hermes --yaml mcp
icm-core --library my-library integrate hermes --yaml hook
```

Review the output before merging it into your profile. The MCP fragment
registers only the server. The hook fragment is optional and still requires
your approval in Hermes. If your profile already has a `hooks:` block, add
`pre_llm_call:` under it. If that event already exists, append only the new
list item. Never redirect a fragment over an existing configuration.
Use the same `--state` as when indexing if you keep the index outside the library.
The `--yaml` option rejects `--write` and paths containing `${` because
Hermes can expand environment references after loading YAML.

If `~/.hermes/config.yaml` already has a `mcp_servers:` block, add only the
`icm-core:` entry under it rather than duplicating the top-level key. Non-BMP
Unicode paths are emitted as literal UTF-8 (`ensure_ascii=False`) so YAML loaders
such as `ruamel.yaml` do not reject UTF-16 surrogate pairs. Hermes expands
`${VAR}` placeholders in `config.yaml`, so avoid library or state paths containing
`${...}` sequences (or inspect the printed snippet before pasting).

Hermes has no `UserPromptSubmit` hook and ICM Core does not approve or trust hooks
automatically. The optional hook follows the shell hook contract verified against
`NousResearch/hermes-agent` commit `bf0203a794a07aac3ff764972ab9087baa4e4f4e`
(`agent/shell_hooks.py` `_serialize_payload` and `_parse_response`,
`agent/turn_context.py` `_collect_pre_llm_call_context`, and
`hermes_cli/subcommands/mcp.py`):

* stdin JSON must set `hook_event_name` to `"pre_llm_call"` and provide a string
  `extra.user_message` (optional `cwd` is used for `cwd_hints`).
  `conversation_history` and all other fields are ignored.
* stdout is `{"context": "..."}` for context or a notice, or empty when
  there is no injection. The [hook limits](#what-the-hook-sends) apply.

If you enable the optional hook, reuse the injected context instead of calling
`icm_route` for the same request (avoid double injection). Private prefixes remain
excluded from the hook and require explicit `include_private` via MCP.

`integrate.status` and `doctor` check only for a direct block-mapping
`mcp_servers.icm-core` key in `~/.hermes/config.yaml` using a small stdlib-only
scan (comments and other sections are ignored). They do not parse flow mappings
or full YAML, do not detect `hooks.pre_llm_call`, and never print file contents.

## What the hook sends

All four adapters add selected public guidance after the marker line. Check
any budget or uncertainty warnings. If a required rule is inaccessible,
only a generic stop notice is sent. If the cache cannot be refreshed,
the hook can ask you to check access and rebuild it. The hook never reads transcripts or
writes files. Its output can reach the client's model provider.

For eligible prompts over 2,000 Unicode code points, the hook sends only the following notice.

> Request too long for this hook. Use icm-core route --json with the full request before acting.

The hook counts after trimming surrounding whitespace and removing the
force prefix, before adding any folder hints. It routes no excerpt, even
for a purely public prompt. Use the same library and pass the entire
request as one argument to `icm-core route --json` if it fits the system
argument limit. Check `blocked`, errors and budget warnings before acting.
Do not retry with private access automatically. The hook cannot force the
client to stop.

The JSON event limit is separate and includes every input byte. Events
over 1,048,576 bytes get no injection. Invalid events, skipped prefixes,
acknowledgements, empty or already marked prompts and later Antigravity
invocations also get none. A miss without context or a budget warning,
or a foreign, unbound or linked index can leave the hook silent. Antigravity returns `{}` for no
injection. The other adapters write nothing.

## Checks

* `scripts/check_clients.py`: real Codex and Claude Code discover the MCP server in
  throwaway profiles (optionally the MCP Python SDK with `ICM_MCP_SDK_PYTHON`).
* `scripts/check_hook_clients.py claude`: Claude Code sends the context in its first
  model request to a fake local API. No model is called.
* The Codex hook needs interactive trust (`/hooks`), so its injection is checked by
  the JSON contract tests, not by a real Codex session.
