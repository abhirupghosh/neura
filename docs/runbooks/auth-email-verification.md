---
doc_id: docs.runbooks.auth-email-verification
title: "Runbook — Auth Email Verification Gate"
section: runbooks
type: runbook
doc_kind: runbook
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-09-21'
last_updated: '2026-09-21'
last_reviewed_at: '2026-09-21'
review_due_at: '2026-12-20'
review_cadence: 90d
human_summary: How to turn on verified-email sign-up in the Neura auth server — why the @abhirupghosh.com suffix check is not ownership proof, what AUTH_REQUIRE_EMAIL_VERIFICATION changes, the rollout and rollback sequence, and the accounts the flag does not retroactively gate.
machine_summary: Operator runbook for AUTH_REQUIRE_EMAIL_VERIFICATION on the auth-server service — default false preserves today's behaviour; set to 1 to make emailAndPassword.requireEmailVerification true and to add the whole emailVerification block (which is what enables better-auth's public /send-verification-email route), routing verification mail through Resend; a missing RESEND_API_KEY fails closed rather than logging the session-equivalent link; rollback by unsetting and redeploying; residual risk is existing rows with "emailVerified" = false, which are not retroactively gated.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- auth
- ops
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/runbooks/auth-email-verification.md
  html: docs/runbooks/auth-email-verification.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - .docs-pairs.yaml
  - neura docs new
  review_required_fields:
  - owners
  - systems
  - related_docs
  - machine_summary
changelog:
- date: '2026-09-21'
  author: neura-docs-cli
  change_type: created
  summary: Created paired Markdown and HTML documentation scaffold.
  content_changed: true
  reviewers: []
  related_pr: null
order: 999
summary: Turn on verified-email sign-up in the Neura auth server with AUTH_REQUIRE_EMAIL_VERIFICATION — rollout, rollback, and the accounts it does not retroactively gate.
---

# Runbook — Auth Email Verification Gate

> **Nobody has run this yet.** The flag ships defaulting to *off*, which is
> byte-for-byte today's behaviour. Nothing below has been exercised against
> production; the first time an operator sets the variable is the validation
> run. Do it outside a busy sign-up window.

## The gap this closes

`auth-server/src/auth.ts` gates `/sign-up/email`, `/sign-in/email` and
`/sign-in/magic-link` on one predicate: the address ends in `@abhirupghosh.com`
(now `isAllowedSignupEmail` in `auth-server/src/auth-policy.ts`).

A suffix check is **not** an ownership proof. On the two password paths
nothing ever confirms the person typing the address can read mail sent to it.
Anyone who can reach the endpoint can register an unclaimed `@abhirupghosh.com`
address — a departed employee's, a never-provisioned one, a plausible guess —
and Better Auth will happily create the account. That matters more here than
in a greenfield app because those accounts are linked by email to legacy
`users` rows carried over from the NextAuth + FastAPI system, so registering
an address can mean inheriting a pre-existing identity rather than creating a
fresh, empty one.

Magic-link sign-in does not have this problem: possession of the link *is* the
proof. That path stays ungated regardless of the flag.

## The flag

| | |
|---|---|
| Name | `AUTH_REQUIRE_EMAIL_VERIFICATION` |
| Service | `auth-server` (the standalone Bun service; not the API, not the frontend) |
| Default | **unset → off**, identical to pre-flag behaviour |
| On values | `1`, `true` (trimmed, case-insensitive) |
| Everything else | off — `0`, `false`, `yes`, `on`, garbage |

When it is on, two things change in `auth.ts`:

- `emailAndPassword.requireEmailVerification` becomes `true` — Better Auth
  refuses password sign-in until the address is verified.
- The whole `emailVerification` block appears (`emailVerificationOptions()`
  in `auth-policy.ts` spreads it in, or returns `{}`) — a verification mail
  goes out at sign-up, through the **same** Resend client, `RESEND_API_KEY`
  and `EMAIL_FROM` default (`Neura <noreply@platform.abhirupghosh.com>`) the magic
  link already uses.

`autoSignInAfterVerification` is on, so clicking the link both verifies and
signs the user in — no second round trip.

### Why the block is conditional, not just its `sendOnSignUp`

Better Auth mounts `POST /api/auth/send-verification-email` publicly and gates
it on nothing but `options.emailVerification?.sendVerificationEmail` being
defined. Its unauthenticated branch looks the address up and mails any user
whose `emailVerified` is false. Defining the callback with
`sendOnSignUp: false` would therefore leave an unauthenticated
mail-anyone-we-know endpoint live on **every** deployment, flag or not — our
Resend account, our sending domain, our reputation. With the flag off the key
is absent and the route returns `400 VERIFICATION_EMAIL_NOT_ENABLED`, exactly
as on main. `hooks.before` also applies the `@abhirupghosh.com` domain gate to that
path as a second lock.

### A missing `RESEND_API_KEY` fails closed

⚠️ The verification URL embeds a one-shot token that, with
`autoSignInAfterVerification`, is worth a **session** for that account. It is
never written to the service log by default: anyone with log read access — or
anyone who can trigger a sign-up for an unclaimed `@abhirupghosh.com` address and
then read the log — could redeem it, which is the exact takeover this flag
exists to prevent.

So when the flag is on and `RESEND_API_KEY` is unset, sign-up **throws**
(HTTP 500) and logs `[auth] RESEND_API_KEY is unset but
AUTH_REQUIRE_EMAIL_VERIFICATION is on — …` with no URL. Set
`AUTH_LOG_VERIFICATION_LINKS=1` to get the old print-the-link behaviour; that
is a **local-development-only** switch and must never be set on a deployed
service.

## Prerequisites

- **Resend is actually sending in production.** The flag makes mail delivery
  a hard sign-up dependency. If `RESEND_API_KEY` is unset on the auth-server
  service, turning the flag on makes every password sign-up return 500.
  Confirm a magic link arrives in a real inbox first.
- **`AUTH_LOG_VERIFICATION_LINKS` is unset** on the service. It is a
  local-development convenience and prints a session-equivalent token to the
  log.
- **`EMAIL_FROM` resolves to a verified Resend sender** for the sending domain.
- Deploy access to the auth-server service's environment variables.

## Rollout

### 1. Prove the mail path

Request a magic link for your own `@abhirupghosh.com` address against production
and confirm it lands in the inbox — not just in the logs. Same client, same
key, same from-address as verification mail, so this is a sufficient probe.

### 2. Count what the flag will lock out

```sql
SELECT count(*) FROM "user" WHERE "emailVerified" = false;
```

These accounts are **not** retroactively gated (see *Residual risk*), but the
number tells you how many humans are one password-reset away from noticing.

### 3. Set the variable on the auth-server service

Set `AUTH_REQUIRE_EMAIL_VERIFICATION=1` on the auth-server service and
redeploy. The value is read once at module load, so a restart is required —
changing it without a redeploy does nothing.

### 4. Watch sign-ups

Tail the auth-server logs for one working day and watch for:

- `[auth] Verification email sent to …` — the happy path.
- `[auth] RESEND_API_KEY is unset but AUTH_REQUIRE_EMAIL_VERIFICATION is on …`
  — **stop and roll back**: step 1 was wrong, and every new sign-up is
  returning 500.
- `[auth] AUTH_LOG_VERIFICATION_LINKS is on — verification link for …` —
  **stop and roll back, then treat every logged link as a leaked
  credential**: that switch must not be set on a deployed service.
- `[auth] Resend error: …` — sending is failing; sign-up will error out.

Then confirm the flag actually took effect:

```sql
SELECT "emailVerified", count(*)
FROM "user"
WHERE "createdAt" > now() - interval '1 day'
GROUP BY 1;
```

New rows should start life `false` and flip to `true` once the link is
clicked.

## Rollback

Unset `AUTH_REQUIRE_EMAIL_VERIFICATION` (or set it to `0`) on the auth-server
service and redeploy. Both switches revert in the same step: no verification
mail is sent, and password sign-in stops checking `emailVerified`. Users who
signed up while the flag was on can sign in immediately, verified or not — no
data migration, nothing to clean up.

## Residual risk — existing accounts are not retroactively gated

The flag only affects sign-*up* and the sign-in check from the moment it is
live. It does **not** go back and invalidate accounts created before it. If an
unclaimed address was already registered during the unverified window, that
account keeps working the instant you roll back, and while the flag is on it
is subject to `requireEmailVerification` like any other — Better Auth will ask
that user to verify before their next password sign-in, but nothing revokes an
already-issued session.

Find the affected accounts:

```sql
SELECT id, email FROM "user" WHERE "emailVerified" = false;
```

Triage them by hand: anything that does not map to a current employee should
be disabled (`isActive = false`) or deleted before you consider the gap
closed. Turning the flag on without doing this pass stops the *next* unclaimed
registration, not the ones already there.

Two smaller caveats worth knowing:

- The verification link is built from the auth server's `baseURL`
  (`FRONTEND_URL` / `BETTER_AUTH_URL`) and does **not** get the per-request
  origin rewrite that `sendMagicLink` applies via
  `getMagicLinkFrontendOrigin`. On a PR-preview frontend the verification link
  points at the primary frontend, not the preview.
- `auth-server/src/*.test.ts` is **not run by CI today** — `.github/workflows/ci.yml`
  runs pytest and the frontend suites only. Run `cd auth-server && bun test`
  by hand when touching this module; a green CI badge says nothing about it.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Sign-up returns 500 | Flag on, no `RESEND_API_KEY` — the send fails closed on purpose | Fix the key (or roll the flag back); no account is stranded half-created |
| A verification URL appears in the logs | `AUTH_LOG_VERIFICATION_LINKS` is set on a deployed service | Unset it, redeploy, and treat every logged link as a leaked credential |
| "Email not verified" on sign-in for an old account | Expected: the flag applies the check to everyone at sign-in time | Have them click the verification mail, or roll back |
| Flag set but nothing changed | Value read once at module load | Redeploy / restart the service |
| Flag set to `yes` / `on` and nothing changed | Only `1` and `true` count | Use `1` |
| Magic-link sign-in broken | Not caused by this flag — magic link is never gated | Look at `sendMagicLink` / Resend, not the gate |

## Escalation

A misconfigured gate blocks sign-up, which is user-facing. Roll back first
(unset the variable, redeploy — under a minute), then debug. Platform team
owns the auth server.

## Changelog

| Date | Author | Kind | Summary | Content changed | Reviewers |
|---|---|---|---|---|---|
| 2026-09-21 | neura-docs-cli | created | Created paired Markdown and HTML documentation scaffold. | true |  |
