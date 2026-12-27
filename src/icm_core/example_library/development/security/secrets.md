---
description: "Handle secrets and tokens."
tags: [secret, token, credentials, api key, leak]
---
# Secrets

## Rotation

If a token reaches a log or a commit, revoke it first, then rotate it, then clean the history.
