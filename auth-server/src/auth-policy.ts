/**
 * Pure sign-up / verification policy helpers for the Neura auth server.
 *
 * These live outside ``auth.ts`` on purpose: that module opens a Postgres pool
 * at import time (``await createDbPool(process.env.DATABASE_URL!)``), so it
 * cannot be imported from a unit test without a live database. Everything here
 * is side-effect free and directly testable.
 */

/** Only addresses in this domain may sign up or sign in. */
export const ALLOWED_EMAIL_DOMAIN = "@abhirupghosh.com";

/** Env var that opts the deployment into verified-email sign-up. */
export const REQUIRE_EMAIL_VERIFICATION_ENV = "AUTH_REQUIRE_EMAIL_VERIFICATION";

/**
 * Whether an email is allowed through the sign-up / sign-in domain gate.
 *
 * Semantics are unchanged from the inline check this replaced: a *missing*
 * email is not rejected here (Better Auth's own validation owns that case);
 * only a present address outside the allowed domain is.
 */
export function isAllowedSignupEmail(email: string | undefined): boolean {
  if (!email) return true;
  return email.endsWith(ALLOWED_EMAIL_DOMAIN);
}

/**
 * Whether sign-up must be gated on a verified email address.
 *
 * Defaults to **false** — today's behaviour. Set
 * ``AUTH_REQUIRE_EMAIL_VERIFICATION=1`` (or ``true``) to turn the gate on.
 * Any other value, including ``0``/``false``/garbage, leaves it off.
 */
export function requireEmailVerification(
  env: NodeJS.ProcessEnv = process.env
): boolean {
  const raw = env[REQUIRE_EMAIL_VERIFICATION_ENV];
  if (!raw) return false;
  const normalized = raw.trim().toLowerCase();
  return normalized === "1" || normalized === "true";
}

/** Env var that opts a deployment into printing sign-in URLs to the log. */
export const LOG_VERIFICATION_LINKS_ENV = "AUTH_LOG_VERIFICATION_LINKS";

/**
 * Whether a verification URL may be written to the service log.
 *
 * Defaults to **false**. The URL embeds a one-shot token that, with
 * ``autoSignInAfterVerification``, is worth a session for that account —
 * so anyone with log read access could claim an unverified @abhirupghosh.com
 * address. Local development still wants the convenience, hence the
 * explicit opt-in rather than an implicit "no mail provider" fallback.
 */
export function logVerificationLinks(
  env: NodeJS.ProcessEnv = process.env
): boolean {
  const raw = env[LOG_VERIFICATION_LINKS_ENV];
  if (!raw) return false;
  const normalized = raw.trim().toLowerCase();
  return normalized === "1" || normalized === "true";
}

/** The shape better-auth's ``emailVerification`` block takes when enabled. */
export interface EmailVerificationConfig<TSend> {
  sendOnSignUp: true;
  autoSignInAfterVerification: true;
  sendVerificationEmail: TSend;
}

/**
 * The ``emailVerification`` slice of the betterAuth config — or nothing.
 *
 * Spread into the config rather than set unconditionally, because
 * better-auth gates its public ``POST /send-verification-email`` route
 * solely on ``options.emailVerification?.sendVerificationEmail`` being
 * defined. Defining the callback with ``sendOnSignUp: false`` would leave
 * that route live on every deployment, and its unauthenticated branch
 * mails any existing user whose ``emailVerified`` is false — i.e. an
 * open relay for our own Resend domain. With the flag off the key is
 * absent and the route 400s exactly as it does on main.
 */
export function emailVerificationOptions<TSend>(
  sendVerificationEmail: TSend,
  env: NodeJS.ProcessEnv = process.env
): { emailVerification?: EmailVerificationConfig<TSend> } {
  if (!requireEmailVerification(env)) return {};
  return {
    emailVerification: {
      sendOnSignUp: true,
      autoSignInAfterVerification: true,
      sendVerificationEmail,
    },
  };
}

/** HTML body for the verification email; mirrors the magic-link template. */
export function verificationEmailHtml(url: string): string {
  return `
            <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; max-width: 480px; margin: 0 auto; padding: 40px 20px;">
              <h2 style="margin: 0 0 16px;">Verify your email</h2>
              <p style="color: #555; line-height: 1.5;">Confirm this address to finish setting up your Neura account.</p>
              <a href="${url}" style="display: inline-block; margin: 24px 0; padding: 12px 32px; background: #111; color: #fff; text-decoration: none; border-radius: 6px; font-weight: 500;">Verify email</a>
              <p style="color: #999; font-size: 13px;">If you didn't create a Neura account, you can safely ignore this email.</p>
            </div>
          `;
}
