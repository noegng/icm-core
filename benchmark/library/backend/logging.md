---
description: "What to log and how to protect personal data in logs."
tags: ["logging", "logs", "log level", "pii", "personal data", "email"]
---
# Logging

## Personal data

Never log a full email address, phone number or name. Pass identifiers through `pii_hash()` before logging them.

## Levels

Use WARN only for something a human must act on; everything else is INFO or DEBUG.
