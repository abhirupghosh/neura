/**
 * Better Auth server configuration.
 *
 * This is the single source of truth for auth on the Next.js side.
 * It connects directly to MySQL, manages sessions, and enforces the
 * @abhirupghosh.com email domain restriction.
 */
import { betterAuth } from "better-auth";
import { magicLink } from "better-auth/plugins";
import { nextCookies } from "better-auth/next-js";
import { createPool } from "mysql2/promise";
import { APIError } from "better-auth/api";
import { createAuthMiddleware } from "better-auth/api";

const pool = createPool({
  host: process.env.MYSQL_HOST || "localhost",
  port: Number(process.env.MYSQL_PORT || 3306),
  user: process.env.MYSQL_USER || "root",
  password: process.env.MYSQL_PASSWORD || "",
  database: process.env.MYSQL_DATABASE || "neura",
  timezone: "Z",
});

export const auth = betterAuth({
  database: pool,
  basePath: "/api/auth",
  secret: process.env.BETTER_AUTH_SECRET,
  baseURL: process.env.BETTER_AUTH_URL,

  emailAndPassword: {
    enabled: true,
    password: {
      // Use bcrypt to stay compatible with existing password hashes
      hash: async (password: string) => {
        const bcrypt = await import("bcryptjs");
        return bcrypt.hash(password, 10);
      },
      verify: async ({ password, hash }: { password: string; hash: string }) => {
        const bcrypt = await import("bcryptjs");
        return bcrypt.compare(password, hash);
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

  // Restrict all sign-ups to @abhirupghosh.com emails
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
      sendMagicLink: async ({ email, url }, _ctx) => {
        // TODO: Replace with a real email provider (Resend, SES, etc.)
        // For now, log the magic link so developers can authenticate in dev.
        console.log(`[better-auth] Magic link for ${email}: ${url}`);
      },
      expiresIn: 600, // 10 minutes
    }),
    nextCookies(),
  ],
});

export type Session = typeof auth.$Infer.Session;
