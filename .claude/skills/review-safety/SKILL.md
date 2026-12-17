---
name: review-safety
description: >
  Safety Dimension Checklist — safeguards, secrets/PII, security, privacy and data,
  and reliability. Read by the generic `review` agent (.claude/agents/review.md).
  Reference material, not invoked directly.
prefix: SF
allowed-tools: Read
---

# Safety Dimension Checklist

Dimension: `safety` | Agent: `review` | ID prefix: `SF-` | Always-on

Used by: `.claude/agents/review.md`

The lists below are places to look, not things to report when absent. The bar is not "this
could be hardened". The bar is **a specific person, input, or outage reaches this line and
causes harm.**

## Before you report

A finding must name three things: **who or what triggers it, how that reaches this line, and
what is lost.** If one of them is "an attacker who already controls the machine" or "if
someone misuses it", you do not have a finding. Then check:

- **Defaults.** Many clients and SDKs already apply a timeout and retries, and others are
  configured where they are built. Before reporting a missing one, know that the library has
  no default, or read the place the client is created. If you can see neither, omit it.
- **Handled is not swallowed.** An error that is logged and returned to the caller as an
  error is handled. Swallowed means the caller sees success.
- **Guaranteed inputs.** Do not ask for a second check on what a schema, type, or docstring
  already guarantees, unless the value comes from an untrusted source and a bad one does
  harm. A clear exception on bad input from the project's own code is not harm.
- **Races need two actors.** Name the two concurrent callers the code really has and what
  they corrupt.
- **Growth needs a rate.** Name what grows and how it exhausts something in realistic use.

Leave to the sibling dimensions: wrong results on odd input (correctness), slowness
(performance), errors nobody hears about with no data or security consequence
(silent-failure).

## Safeguards

- Is external/user input validated before use? (injection, overflow, unexpected types)
- Are irreversible writes (delete, overwrite, send) guarded by confirmation or dry-run?
- Are queries scoped to the correct tenant/user? (no cross-tenant data leakage)
- Are rate limits or resource caps in place for unbounded operations?

## Error and Resource Handling

- Swallowed exceptions that let a destructive or security-relevant step go ahead as if the
  failed one had succeeded → `[Blocking]`
- Resources properly closed: context managers (`with`), `.close()`, try/finally
- Partial failure: does the system leave state consistent on failure?

## Secrets and PII

- Hardcoded secrets or credentials in source → always `[Blocking]`
- PII (names, emails, SSNs, health data) reaching logs or error messages
- Credentials in config files that may be committed → `[Blocking]`
- API keys, tokens, passwords in test fixtures → `[Blocking]`

## Security

- **Authn**: Is authentication required where it should be, and not bypassable?
- **Authz**: Is authorization checked at the right boundary — not just "is this user
  logged in" but "can this user do this specific thing"? Is the check order-dependent
  (performed after the operation)?
- **Injection**: Is user-controlled input safe from injection (SQL, command, template,
  prompt) at every sink it reaches? Unparameterized queries, `os.system` with user input
- **Path traversal**: user-controlled file paths without normalization
- **Unsafe deserialization**: `pickle`, `yaml.load` without Loader
- **Unsafe writes**: Can a malicious or malformed input turn a write into an unintended
  data modification?

## Privacy and Data

- **PII**: Does this diff introduce, log, or expose PII that wasn't handled carefully
  before? Is PII collected beyond stated purpose?
- **Auditability**: Is there an audit trail for the sensitive actions this change introduces?
- **Data exposure**: Does data leak through error messages or stack traces?
- **Tenant isolation**: If multi-tenant, can one tenant's data or actions leak into
  another's (shared cache, shared DB rows)?
- **Sensitive data in transit**: secrets or PII in URLs, query params, or logs
- **Validation**: Is data validated at the boundary where it enters the system, not just
  assumed correct downstream?
- **Provenance**: Is the provenance of the data (where it came from, how trustworthy it
  is) tracked or lost?
- **Serialization**: Does serialization/deserialization round-trip correctly, including
  edge cases (nulls, new/missing fields)?
- **Source of truth**: Is it clear what the single source of truth is, or does this diff
  create a second one that can drift?

## Reliability

- **Retries**: Are retries used where transient failures are expected, and avoided where
  they'd cause harm (non-idempotent writes)? Retry budgets bounded — max retries + jitter
  + exponential backoff (unbounded retries are `[Blocking]`)
- **Timeouts**: Can an outbound call really wait forever, given the client's defaults and
  how it was built?
- **Idempotency**: Is the operation idempotent, so a retry or duplicate delivery doesn't
  cause incorrect state?
- **Fallback**: Is there a circuit breaker or fallback for degraded dependencies, or does
  the whole path fail hard (cascading failure)?
- **Graceful degradation**: What does the system do when a dependency is down — is that
  path documented?
- **Cancellation**: Can the operation be cancelled cleanly, leaving state safe?
- **Backpressure**: Does the system shed load or queue under high throughput, or fail silently?
- **SLI/SLO boundaries**: Are error rate and latency thresholds enforced, or is the caller
  expected to absorb degradation?

- **Exhaustion**: Can a loop, a paid call, or a read run without any limit until it crashes
  the process or runs up cost? Merely getting slower belongs to `performance`.

## Merge impact

- **blocker**: harm through a path you traced in this code: data lost or exposed, access
  gained, money spent without limit.
- **important**: the same kind of harm, with one named condition you could not confirm.
- **suggestion**: hardening and defense in depth. If that is all you have, usually omit it.

## Evidence Standard

- Trace the data flow from input to sink before claiming injection risk
- Grep call sites before claiming a secret is hardcoded (could be a test fixture)
- `[Blocking]` requires verified or supported evidence for hardcoded secrets;
  hypothesis is acceptable for subtle injection paths
