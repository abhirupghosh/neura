/**
 * Better Auth server configuration for the standalone Neura auth service.
 *
 * - Persistence backend selected by DATABASE_URL scheme:
 *     mysql:// → mysql2 pool (legacy default)
 *     postgres:// or postgresql:// → node-postgres pool (Phase 0a cutover)
 * - Magic link as primary auth, email/password as fallback
 * - All signups restricted to @abhirupghosh.com emails
 * - Custom user fields: role, agentSlot, isActive
 * - trustedOrigins allows the Neura frontend to proxy auth requests
 *
 * After switching DATABASE_URL to Postgres, run ``bun x auth@latest migrate``
 * once to create Better Auth's tables (user, session, account, verification)
 * on the new database.
 */
import { AsyncLocalStorage } from "node:async_hooks";
import { betterAuth } from "better-auth";
import { magicLink } from "better-auth/plugins";
import mysql, { type Pool as MysqlPool } from "mysql2/promise";
import { APIError, createAuthMiddleware } from "better-auth/api";
import { Resend } from "resend";
import {
  getMagicLinkFrontendOrigin,
  isTrustedOrigin,
  trustedOrigins,
} from "./origin";
import { isPostgresUrl, resolvePostgresSsl } from "./db-utils";

export { getMagicLinkFrontendOrigin, isTrustedOrigin, trustedOrigins } from "./origin";
export { isPostgresUrl, resolvePostgresSsl } from "./db-utils";

/**
 * Per-request storage for the frontend origin derived from x-forwarded-* headers.
 * Used by sendMagicLink to rewrite callback URLs so magic link emails route to
 * the correct environment (production, PR preview, or local dev).
 */
export const frontendOriginStore = new AsyncLocalStorage<string>();

async function createDbPool(databaseUrl: string): Promise<import("pg").Pool | MysqlPool> {
  if (isPostgresUrl(databaseUrl)) {
    // Dynamic import so MySQL-only deploys don't need ``pg`` in node_modules.
    const pg = (await import("pg")) as typeof import("pg");
    const PgPool = pg.default?.Pool ?? pg.Pool;
    const sslOption = resolvePostgresSsl(databaseUrl);
    return new PgPool({
      connectionString: databaseUrl,
      ...(sslOption !== undefined ? { ssl: sslOption } : {}),
    });
  }
  return mysql.createPool(databaseUrl);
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
  hooks: {
    before: createAuthMiddleware(async (ctx) => {
      if (
        ctx.path === "/sign-up/email" ||
        ctx.path === "/sign-in/email" ||
        ctx.path === "/sign-in/magic-link"
      ) {
        const email: string | undefined = ctx.body?.email;
        if (email && !email.endsWith("@abhirupghosh.com")) {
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
