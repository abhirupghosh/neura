/**
 * Better Auth server configuration for the standalone Neura auth service.
 *
 * - PostgreSQL for persistence (Railway-managed)
 * - Magic link as primary auth, email/password as fallback
 * - All signups restricted to @abhirupghosh.com emails
 * - Custom user fields: role, agentSlot, isActive
 * - trustedOrigins allows the Neura frontend to proxy auth requests
 */
import { betterAuth } from "better-auth";
import { magicLink } from "better-auth/plugins";
import { Pool } from "pg";
import { APIError, createAuthMiddleware } from "better-auth/api";

const pool = new Pool({
  connectionString: process.env.DATABASE_URL,
});

// Frontend origins that are allowed to call this auth server.
// In production, the Next.js frontend reverse-proxies /api/auth/* here.
const trustedOrigins = [
  process.env.FRONTEND_URL || "http://localhost:7891",
  "https://*.railway.app",
  "http://localhost:3000",
  "http://localhost:7891",
];

export const auth = betterAuth({
  baseURL: process.env.BETTER_AUTH_URL
    ? `https://${process.env.BETTER_AUTH_URL}`
    : "http://localhost:4000",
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
        input: true,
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
        // TODO: Wire up a real email provider (Resend, SES, etc.)
        // For now, log the link so developers can authenticate in dev/staging.
        console.log(`[auth] Magic link for ${email}: ${url}`);
      },
      expiresIn: 600, // 10 minutes
    }),
  ],
});
