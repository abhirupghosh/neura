/**
 * Better Auth server configuration for the standalone Neura auth service.
 *
 * - Persistence backend: Postgres via DATABASE_URL
 * - Magic link as primary auth, email/password as fallback
 * - All signups restricted to @abhirupghosh.com emails
 * - Custom user fields: role, agentSlot, isActive
 * - trustedOrigins allows the Neura frontend to proxy auth requests
 *
 * Run ``bun x auth@latest migrate`` once to create Better Auth's tables
 * (user, session, account, verification) on the database.
 */
import { AsyncLocalStorage } from "node:async_hooks";
import { betterAuth } from "better-auth";
import { magicLink } from "better-auth/plugins";
import { APIError, createAuthMiddleware } from "better-auth/api";
import { Resend } from "resend";
import {
  getMagicLinkFrontendOrigin,
  isTrustedOrigin,
  trustedOrigins,
} from "./origin";
import { isPostgresUrl, resolvePostgresSsl } from "./db-utils";
import {
  emailVerificationOptions,
  isAllowedSignupEmail,
  logVerificationLinks,
  requireEmailVerification,
  verificationEmailHtml,
} from "./auth-policy";

export { getMagicLinkFrontendOrigin, isTrustedOrigin, trustedOrigins } from "./origin";
export { isPostgresUrl, resolvePostgresSsl } from "./db-utils";
export {
  ALLOWED_EMAIL_DOMAIN,
  emailVerificationOptions,
  isAllowedSignupEmail,
  logVerificationLinks,
  requireEmailVerification,
  verificationEmailHtml,
} from "./auth-policy";

/**
 * Per-request storage for the frontend origin derived from x-forwarded-* headers.
 * Used by sendMagicLink to rewrite callback URLs so magic link emails route to
 * the correct environment (production, PR preview, or local dev).
 */
export const frontendOriginStore = new AsyncLocalStorage<string>();

async function createDbPool(databaseUrl: string): Promise<import("pg").Pool> {
  if (!isPostgresUrl(databaseUrl)) {
    throw new Error("DATABASE_URL must use a Postgres URL scheme");
  }
  const pg = (await import("pg")) as typeof import("pg");
  const PgPool = pg.default?.Pool ?? pg.Pool;
  const sslOption = resolvePostgresSsl(databaseUrl);
  return new PgPool({
    connectionString: databaseUrl,
    ...(sslOption !== undefined ? { ssl: sslOption } : {}),
  });
}

const pool = await createDbPool(process.env.DATABASE_URL!);

export const auth = betterAuth({
  // baseURL must point to the FRONTEND (not the auth server) because the
  // frontend reverse-proxies /api/auth/* to the auth server. Magic-link
  // callback URLs, CSRF origin checks, and post-auth redirects all use this.
  // NOTE: Better Auth also reads BETTER_AUTH_URL from env and overrides this.
  // In Railway, set BETTER_AUTH_URL to the frontend domain (not the auth server).
  baseURL: process.env.FRONTEND_URL || "http://localhost:7891",
  secret: process.env.BETTER_AUTH_SECRET,

  database: pool,

  trustedOrigins,

  emailAndPassword: {
    enabled: true,
    // Off by default: with AUTH_REQUIRE_EMAIL_VERIFICATION unset this is false,
    // which is exactly the pre-flag behaviour (password sign-in works without
    // the address ever having been proven).
    requireEmailVerification: requireEmailVerification(),
    password: {
      // Use bcrypt for compatibility with passwords migrated from the legacy
      // NextAuth + FastAPI system. Better Auth defaults to scrypt.
      hash: async (password: string) => {
        const bcrypt = await import("bcryptjs");
        return bcrypt.default.hash(password, 10);
      },
      verify: async ({
        password,
        hash,
      }: {
        password: string;
        hash: string;
      }) => {
        const bcrypt = await import("bcryptjs");
        return bcrypt.default.compare(password, hash);
      },
    },
  },

  // Ownership proof for the password sign-up path. The @abhirupghosh.com suffix
  // check below proves nothing about who controls the address, so an unclaimed
  // address could be registered and linked to a legacy `users` row. Gating that
  // behind a verified email closes the gap — but only once an operator flips
  // AUTH_REQUIRE_EMAIL_VERIFICATION, so the default deploy is unchanged.
  // Magic-link sign-in already proves ownership and is deliberately not gated.
  //
  // Spread, not set: defining `sendVerificationEmail` is what turns on
  // better-auth's public POST /send-verification-email route, whose
  // unauthenticated branch mails any existing unverified user. See
  // emailVerificationOptions.
  ...emailVerificationOptions(
    async ({ user, url }: { user: { email: string }; url: string }) => {
      const resendKey = process.env.RESEND_API_KEY;
      if (!resendKey) {
        // `url` carries a one-shot token that, with
        // autoSignInAfterVerification, is a session for this account.
        // This callback only exists when an operator turned verification
        // ON, so a missing mail provider is a misconfiguration: fail
        // closed (the sign-up 500s and gets noticed) rather than write a
        // credential into the service log where anyone with log access
        // could redeem it.
        if (logVerificationLinks()) {
          console.log(
            `[auth] AUTH_LOG_VERIFICATION_LINKS is on — verification link for ${user.email}: ${url}`
          );
          return;
        }
        console.error(
          "[auth] RESEND_API_KEY is unset but AUTH_REQUIRE_EMAIL_VERIFICATION is on — " +
            "cannot send a verification email. Set RESEND_API_KEY, or " +
            "AUTH_LOG_VERIFICATION_LINKS=1 for local development."
        );
        throw new Error(
          "Verification email could not be sent: RESEND_API_KEY is not configured"
        );
      }

      const resend = new Resend(resendKey);
      const { error } = await resend.emails.send({
        from: process.env.EMAIL_FROM || "Neura <noreply@platform.abhirupghosh.com>",
        to: user.email,
        subject: "Verify your Neura email address",
        html: verificationEmailHtml(url),
      });

      if (error) {
        console.error("[auth] Resend error:", error);
        throw new Error(`Failed to send verification email: ${error.message}`);
      }
      console.log(`[auth] Verification email sent to ${user.email}`);
    }
  ),

  user: {
    additionalFields: {
      role: {
        type: "string",
        required: false,
        defaultValue: "viewer",
        input: false,
      },
      agentSlot: {
        type: "string",
        required: false,
        input: false,
      },
      isActive: {
        type: "boolean",
        required: false,
        defaultValue: true,
        input: false,
      },
    },
  },

  session: {
    expiresIn: 60 * 60 * 24 * 7, // 7 days
    updateAge: 60 * 60 * 24, // refresh daily
  },

  // Restrict all sign-ups and magic-link sign-ins to @abhirupghosh.com emails.
  // `/send-verification-email` is on the list because better-auth mounts it
  // publicly and its unauthenticated branch will mail whatever address it is
  // handed — the domain gate is the second lock behind
  // emailVerificationOptions not defining the route at all when the flag is
  // off.
  hooks: {
    before: createAuthMiddleware(async (ctx) => {
      if (
        ctx.path === "/sign-up/email" ||
        ctx.path === "/sign-in/email" ||
        ctx.path === "/sign-in/magic-link" ||
        ctx.path === "/send-verification-email"
      ) {
        const email: string | undefined = ctx.body?.email;
        if (!isAllowedSignupEmail(email)) {
          throw new APIError("BAD_REQUEST", {
            message: "Only @abhirupghosh.com email addresses are allowed.",
          });
        }
      }
    }),
  },

  plugins: [
    magicLink({
      sendMagicLink: async ({ email, url }) => {
        // Prefer the explicit callbackURL origin, with forwarded headers as a
        // fallback, so preview frontends can use shared auth infrastructure.
        const frontendOrigin = getMagicLinkFrontendOrigin(
          url,
          frontendOriginStore.getStore() || "",
          trustedOrigins
        );
        if (frontendOrigin) {
          const parsed = new URL(url);
          url = `${frontendOrigin}${parsed.pathname}${parsed.search}`;
          console.log(`[auth] Rewrote magic link to: ${frontendOrigin} (was ${parsed.origin})`);
        }

        const resendKey = process.env.RESEND_API_KEY;
        if (!resendKey) {
          console.log(`[auth] No RESEND_API_KEY — magic link for ${email}: ${url}`);
          return;
        }

        const resend = new Resend(resendKey);
        const { error } = await resend.emails.send({
          from: process.env.EMAIL_FROM || "Neura <noreply@platform.abhirupghosh.com>",
          to: email,
          subject: "Your Neura sign-in link",
          html: `
            <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; max-width: 480px; margin: 0 auto; padding: 40px 20px;">
              <h2 style="margin: 0 0 16px;">Sign in to Neura</h2>
              <p style="color: #555; line-height: 1.5;">Click the button below to sign in. This link expires in 10 minutes.</p>
              <a href="${url}" style="display: inline-block; margin: 24px 0; padding: 12px 32px; background: #111; color: #fff; text-decoration: none; border-radius: 6px; font-weight: 500;">Sign in</a>
              <p style="color: #999; font-size: 13px;">If you didn't request this, you can safely ignore this email.</p>
            </div>
          `,
        });

        if (error) {
          console.error("[auth] Resend error:", error);
          throw new Error(`Failed to send magic link: ${error.message}`);
        }
        console.log(`[auth] Magic link sent to ${email}`);
      },
      expiresIn: 600, // 10 minutes
    }),
  ],
});
