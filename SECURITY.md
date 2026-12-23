# Security

## Reporting a problem

Report a vulnerability privately: open the repository's **Security** tab and choose
**Report a vulnerability**. Do not open a public issue.

Include what you found, how to reproduce it, and what it exposes. This is a
one-maintainer project with no service-level promise; expect a first reply within about a
week.

## What counts here

Guacamayo runs on the maintainer's machine. It has no hosted service and no user accounts.
The reports that matter most are:

- **Private material in the public tree.** `.sounding/` holds personal memory and is
  git-ignored, apart from `queue.md` and `refs/`. Session prompts, client names or secrets
  appearing in any tracked file are a security problem, even when no credential is involved.
- **Hooks and scripts that run commands** (`.claude/hooks/`, `scripts/`): command injection,
  or writing outside the repository.
- **The review package** (`src/review/`) treating text from a reviewed repository as
  instructions.

## Supported versions

Only the `main` branch.
