"""Write the synthetic benchmark library (fictional company "Larkspur Robotics").

The library is generated from this file so that its content is reviewable in one
place. It is frozen with the tasks before any measurement (see PROTOCOL.md).
Run: python3 make_library.py  (rewrites benchmark/library/ from scratch)
"""

import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "library"

CONTEXTS = {
    "": ("Larkspur Robotics engineering handbook. Every rule is fictional.", "Larkspur handbook",
         "Apply the team rules below when they are relevant and name the rule you apply. "
         "If no rule covers the question, say so instead of inventing one."),
    "backend": ("Server-side services and public APIs.", "Backend", "Public APIs are contracts: never break a field that clients read."),
    "release": ("Release trains, hotfixes and feature flags.", "Releases", "Every release has a named owner and a rollback plan."),
    "quality": ("Tests, code review and commits.", "Quality", "Do not weaken a test to make it pass."),
    "security": ("Secrets and third-party code.", "Security", "Use fictional data in examples and never paste a live credential."),
    "operations": ("On-call, incidents and data handling.", "Operations", "Write down the time of every action during an incident."),
    "frontend": ("Web application UI.", "Frontend", "Ship UI changes behind the design system components."),
    "mobile": ("iOS and Android apps.", "Mobile", "Mobile releases go through the app stores; plan for review delays."),
    "docs": ("Architecture documentation.", "Documentation", "Write for the engineer who joins next year."),
    "ml": ("Machine learning models and evaluation.", "Machine learning", "Keep training and evaluation data apart."),
}

CARDS = {
    "backend/api-errors.md": dict(
        description="Error responses of the public HTTP API.",
        tags=["api", "errors", "error response", "status code", "validation", "http"],
        weak=["http"],
        title="API error responses",
        sections=[
            ("Error body", "Every error returns a JSON body `{\"error\": {\"code\": \"...\", \"message\": \"...\", \"trace_id\": \"...\"}}`. "
             "The `trace_id` is mandatory so support can find the request in the logs."),
            ("Status codes", "Use 422 for a request that is well-formed but fails validation, and 400 only for malformed JSON. "
             "Never return 200 with an error inside the body."),
        ]),
    "backend/pagination.md": dict(
        description="Paginate list endpoints of the public API.",
        tags=["pagination", "list endpoint", "page", "cursor", "public api"],
        title="Public API pagination",
        sections=[
            ("Tokens", "Public list endpoints use opaque `page_token` cursors, never page numbers. "
             "The response carries `next_page_token`, empty on the last page."),
            ("Page size", "The maximum `page_size` on the public API is 200; the default is 50. Larger requests are clamped, not rejected."),
        ]),
    "backend/internal-apis.md": dict(
        description="Conventions for service-to-service APIs inside the cluster.",
        tags=["internal api", "grpc", "service to service", "internal service"],
        title="Internal service APIs",
        sections=[
            ("Transport", "Internal services talk gRPC with deadlines set by the caller. Internal list calls may return up to 1000 items per page."),
            ("Latency", "The p95 latency budget for internal calls is 800 ms. Internal APIs may change with a two-week notice in the #platform channel."),
        ]),
    "backend/rate-limits.md": dict(
        description="Rate limiting of public endpoints.",
        tags=["rate limit", "throttling", "429", "quota"],
        title="Rate limits",
        sections=[
            ("Responses", "When a client exceeds its quota, answer 429 with a `Retry-After` header expressed in seconds. "
             "Default quota: 600 requests per minute per API key."),
        ]),
    "backend/migrations.md": dict(
        description="Change database schemas without downtime.",
        tags=["migration", "database", "schema", "column", "postgres"],
        title="Database migrations",
        sections=[
            ("Expand and contract", "Split every breaking schema change into an expand migration and a contract migration, "
             "shipped in two separate deploys. Never drop or rename a column in the same deploy that stops using it."),
            ("Locks", "Create indexes with `CREATE INDEX CONCURRENTLY`. A migration must not hold a table lock for more than 2 seconds."),
        ]),
    "backend/performance.md": dict(
        description="Latency budgets and performance regressions.",
        tags=["performance", "latency", "p95", "slow", "regression budget"],
        title="Performance budgets",
        sections=[
            ("Public API budget", "The p95 latency budget of public API endpoints is 300 ms, measured at the load balancer."),
            ("Regressions", "A benchmark regression above 10 % on a tracked endpoint blocks the merge until it is explained in the PR."),
        ]),
    "backend/logging.md": dict(
        description="What to log and how to protect personal data in logs.",
        tags=["logging", "logs", "log level", "pii", "personal data", "email"],
        title="Logging",
        sections=[
            ("Personal data", "Never log a full email address, phone number or name. Pass identifiers through `pii_hash()` before logging them."),
            ("Levels", "Use WARN only for something a human must act on; everything else is INFO or DEBUG."),
        ]),
    "release/backend-release.md": dict(
        description="Monthly release train of the backend services.",
        tags=["backend release", "release branch", "release train", "cut"],
        title="Backend release train",
        sections=[
            ("Branch", "The backend release branch for a month is named `release/be-YYYY.MM`, for example `release/be-2027.03`. "
             "It is cut on the first Tuesday of the month."),
            ("Freeze", "Only fixes with a linked incident or a release-blocker label enter the branch after the cut."),
        ]),
    "release/mobile-release.md": dict(
        description="Release of the iOS and Android apps.",
        tags=["mobile release", "app release", "app store", "phased rollout"],
        title="Mobile app release",
        sections=[
            ("Branch", "Mobile release branches are named `release/app-vMAJOR.MINOR`, for example `release/app-v5.2`."),
            ("Rollout", "Use a phased rollout: 5 %, then 20 % after 48 hours, then 100 %. Halt if the crash-free rate drops below 99.5 %."),
        ]),
    "release/hotfix.md": dict(
        description="Ship an urgent fix outside the release train.",
        tags=["hotfix", "urgent fix", "patch", "emergency"],
        title="Hotfixes",
        sections=[
            ("Backend hotfix", "A backend hotfix branch is named `hf/<ticket>` and needs two approvals, one of them from the SRE rotation."),
            ("Mobile hotfix", "Request an expedited app store review only when the crash rate is above 1 %; otherwise wait for the next release."),
        ]),
    "release/feature-flags.md": dict(
        description="Name, roll out and remove feature flags.",
        tags=["feature flag", "flag", "toggle", "rollout"],
        weak=["rollout"],
        title="Feature flags",
        sections=[
            ("Naming", "Flags are named `ff_<team>_<feature>` in snake case, for example `ff_billing_new_invoice`."),
            ("Removal", "Remove a flag and its dead code within 30 days after it reaches 100 %."),
        ]),
    "quality/testing.md": dict(
        description="Unit and integration test conventions.",
        tags=["tests", "unit test", "integration test", "coverage", "pytest"],
        title="Testing conventions",
        sections=[
            ("Files", "Unit test files end in `_spec.py` and live next to the code they test. "
             "Tests that touch the network or disk are marked `@pytest.mark.slow_io`."),
            ("Coverage", "Changed lines need at least 85 % coverage; the CI comment shows the figure."),
        ]),
    "quality/flaky.md": dict(
        description="Handle tests that fail intermittently.",
        tags=["flaky", "intermittent", "unstable test", "quarantine"],
        title="Flaky tests",
        sections=[
            ("Quarantine", "Label a flaky test `quarantine:flaky`; the quarantine expires automatically after 14 days and the test fails the build again. "
             "Never add retries to hide it."),
        ]),
    "quality/code-review.md": dict(
        description="Size and approvals of pull requests.",
        tags=["code review", "pull request", "pr", "approval", "reviewer"],
        title="Code review",
        sections=[
            ("Size", "Keep a pull request under 400 changed lines, generated files excluded. Split larger work into stacked PRs."),
            ("Approvals", "Changes under `core/` need two approvals; elsewhere one approval is enough."),
        ]),
    "quality/commits.md": dict(
        description="Commit message format.",
        tags=["commit", "commit message", "git message"],
        title="Commit messages",
        sections=[
            ("Code repositories", "Start every commit message with the ticket key and a colon, for example `LRK-482: fix invoice rounding`."),
            ("Documentation repository", "In the docs repository, start commit messages with `docs:` instead of a ticket key."),
        ]),
    "security/secrets.md": dict(
        description="Store, rotate and revoke secrets.",
        tags=["secret", "credential", "token", "api key", "password", "vault"],
        title="Secrets",
        sections=[
            ("Storage", "Secrets live in Vaultkeeper under `kv/<team>/<service>`; never in environment files committed to git."),
            ("Leaks and rotation", "If a secret leaks, revoke it first, then issue a new one, then clean the git history. Rotate every secret at least every 90 days."),
        ]),
    "security/dependencies.md": dict(
        description="Add third-party dependencies safely.",
        tags=["dependency", "library", "package", "license", "third party"],
        weak=["library"],
        title="Third-party dependencies",
        sections=[
            ("Review", "A new dependency needs the `deps-review` label on the PR. Allowed licenses: MIT, Apache-2.0 and BSD; GPL needs legal approval."),
        ]),
    "operations/on-call.md": dict(
        description="Pages, severities and response times.",
        tags=["on-call", "page", "pager", "severity", "sev1", "sev2"],
        title="On-call",
        sections=[
            ("Severities", "SEV1 means customer-facing outage: acknowledge within 15 minutes. SEV2 means degraded service: acknowledge within 1 hour."),
            ("Paging", "Page people through Siren, never by direct message. The incident commander is the first person to acknowledge."),
        ]),
    "operations/postmortem.md": dict(
        description="Write the postmortem after an incident.",
        tags=["postmortem", "incident review", "retrospective", "root cause"],
        title="Postmortems",
        sections=[
            ("Deadline and template", "Publish the postmortem within 5 business days. Sections: Impact, Timeline, Root causes, Actions. "
             "Each action has one owner and a due date."),
        ]),
    "operations/data-retention.md": dict(
        description="How long data is kept.",
        tags=["retention", "data retention", "delete data", "telemetry", "audit log"],
        title="Data retention",
        sections=[
            ("Durations", "Product telemetry is kept 30 days. Audit logs are kept 400 days. User data exports are deleted 7 days after they are generated."),
        ]),
    "frontend/design-tokens.md": dict(
        description="Colors and spacing in the web app.",
        tags=["design tokens", "color", "css", "theme", "spacing"],
        title="Design tokens",
        sections=[
            ("Colors", "Use the `--lk-color-*` CSS variables; never write hex color values in components."),
            ("Spacing", "Spacing uses the 4 px scale tokens `--lk-space-1` to `--lk-space-8`."),
        ]),
    "frontend/accessibility.md": dict(
        description="Accessibility requirements of the web app.",
        tags=["accessibility", "a11y", "contrast", "screen reader", "aria"],
        title="Accessibility",
        sections=[
            ("Requirements", "Text contrast is at least 4.5:1. Every icon-only button has an `aria-label`. All flows work with the keyboard alone."),
        ]),
    "frontend/i18n.md": dict(
        description="Translate the web app.",
        tags=["i18n", "translation", "localization", "strings", "locale"],
        title="Internationalization",
        sections=[
            ("Strings", "User-facing strings live in `locales/<lang>/messages.ftl` (Fluent syntax). Never build a sentence by concatenating translated fragments."),
        ]),
    "frontend/browser-support.md": dict(
        description="Browsers supported by the web app.",
        tags=["browser support", "browsers", "safari", "chrome", "firefox"],
        title="Browser support",
        sections=[
            ("Matrix", "Support the last two versions of Chrome, Firefox and Edge, and Safari 17 or later. Internet Explorer is not supported."),
        ]),
    "mobile/platform-support.md": dict(
        description="Minimum OS versions of the mobile apps.",
        tags=["ios", "android", "minimum version", "os support"],
        title="Mobile platform support",
        sections=[
            ("Minimum versions", "The apps support iOS 17 or later and Android API level 29 or later."),
        ]),
    "docs/adr.md": dict(
        description="Record architecture decisions.",
        tags=["adr", "architecture decision", "decision record", "design doc"],
        title="Architecture decision records",
        sections=[
            ("Format", "ADRs live in `docs/adr/NNNN-title.md` with a four-digit number. Status is Proposed, Accepted or Superseded; "
             "a superseded ADR links to its replacement."),
        ]),
    "ml/evaluation.md": dict(
        description="Evaluate machine learning models.",
        tags=["model evaluation", "eval set", "benchmark", "model card", "training data"],
        title="Model evaluation",
        sections=[
            ("Frozen eval sets", "Freeze every evaluation set with a SHA-256 hash recorded in the model card. Never train on an evaluation set."),
            ("Model cards", "Each released model has a model card listing training data sources, evaluation results and known limits."),
        ]),
}

PROFILE = """# Profile of the benchmark library (fictional).
version = 1
budget = 2000
"""


def flow(items):
    return "[" + ", ".join('"' + i + '"' for i in items) + "]"


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    for folder, (description, title, rules) in CONTEXTS.items():
        path = OUT / folder / "CONTEXT.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'---\ndescription: "{description}"\n---\n# {title}\n\n{rules}\n', encoding="utf-8")
    for rel, card in CARDS.items():
        head = [f'description: "{card["description"]}"', f"tags: {flow(card['tags'])}"]
        if card.get("weak"):
            head.append(f"weak: {flow(card['weak'])}")
        body = "\n\n".join(f"## {h}\n\n{t}" for h, t in card["sections"])
        (OUT / rel).write_text("---\n" + "\n".join(head) + f"\n---\n# {card['title']}\n\n{body}\n", encoding="utf-8")
    (OUT / "icm.toml").write_text(PROFILE, encoding="utf-8")
    print(f"{len(CARDS)} cards, {sum(len(c['sections']) for c in CARDS.values())} sections in {OUT}")


if __name__ == "__main__":
    main()
