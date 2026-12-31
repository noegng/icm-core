# Contributing to ICM Core

Thank you for your interest. ICM Core is licensed under the
[Apache License 2.0](LICENSE). Unless you state otherwise, any contribution you
submit is licensed under the same terms (section 5 of the license). Only send
code you have the right to license this way.

## Ground rules

* **Standard library first.** The core must run with Python 3.11+ and no
  dependency. Optional features go behind an extra (`e5`, `tokens`) with pinned
  versions. Propose any new dependency in an issue first.
* **Keep routing local.** Routing, hooks and the MCP server must make no
  network calls and leave the source Markdown untouched. The CLI maintains
  a private SQLite cache in the state directory. Hooks and MCP refresh
  their view in memory. Keep any additional outputs explicit.
* **No personal content.** Examples and tests use the fictional library in
  `src/icm_core/example_library`. Never commit real names, paths, prompts,
  transcripts, logs or keys. `scripts/check_hygiene.py` runs in CI.
* **Library rules live in `icm.toml`.** If a behaviour only makes sense for one
  library, it belongs in the profile, not in the engine.

## Workflow

```bash
python3 -I scripts/run_tests.py
python3 scripts/check_hygiene.py
python3 -I benchmark/bench.py verify
python3 -I benchmark/followup/study.py verify
```

1. Open an issue describing the behaviour you expect and a request that shows it.
2. Add or update a test first: routing changes need a case in
   `tests/example_cases.json` or a dedicated test, with a counter-example.
3. Keep the suite green on the lowest supported Python.
4. Never weaken an existing assertion to make a test pass; explain the change of
   expectation in the pull request instead.
5. Both published test sets have already been evaluated. Keep the original
   requests, protocols, scripts and observations intact. Freeze new inputs
   for new hypotheses. Use only `verify` on the historical benchmark in the
   working tree. Its measurement commands overwrite files.

## Reporting a security issue

Please do not open a public issue for a vulnerability. Report it privately
through [GitHub security advisories](https://github.com/noegng/icm-core/security/advisories/new).
