import { describe, expect, test, beforeEach, afterEach } from "bun:test";

import { isPostgresUrl, resolvePostgresSsl } from "./db-utils";
import { getMagicLinkFrontendOrigin, isTrustedOrigin } from "./origin";
// NOTE: never import "./auth" here — it opens a Postgres pool at module load
// and would require a live DATABASE_URL. Policy helpers live in ./auth-policy
// precisely so they can be tested without one.
import {
  ALLOWED_EMAIL_DOMAIN,
  emailVerificationOptions,
  isAllowedSignupEmail,
  logVerificationLinks,
  requireEmailVerification,
  verificationEmailHtml,
} from "./auth-policy";

/**
 * Test helper: scope a set of process.env mutations to a single test.
 * Saves prior values, applies the patch, runs the body, restores afterward.
 * `undefined` means "delete the var".
 */
function withEnv<T>(patch: Record<string, string | undefined>, body: () => T): T {
  const prior: Record<string, string | undefined> = {};
  for (const key of Object.keys(patch)) prior[key] = process.env[key];
  try {
    for (const [key, value] of Object.entries(patch)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
    return body();
  } finally {
    for (const [key, value] of Object.entries(prior)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
  }
}

describe("isPostgresUrl detection", () => {
  test("treats postgres:// as Postgres", () => {
    expect(isPostgresUrl("postgres://user:pw@localhost:5432/neura")).toBe(true);
  });

  test("treats postgresql:// as Postgres", () => {
    expect(isPostgresUrl("postgresql://user:pw@localhost:5432/neura")).toBe(true);
  });

  test("treats postgresql+asyncpg:// as Postgres (asyncpg scheme)", () => {
    expect(
      isPostgresUrl("postgresql+asyncpg://user:pw@db.railway.app:5432/neura")
    ).toBe(true);
  });

  test("treats mysql:// as not Postgres", () => {
    expect(isPostgresUrl("mysql://user:pw@localhost:3306/neura")).toBe(false);
  });

  test("treats invalid URLs as not Postgres", () => {
    expect(isPostgresUrl("not-a-url")).toBe(false);
    expect(isPostgresUrl("")).toBe(false);
  });
});

describe("resolvePostgresSsl", () => {
  // These tests exercise the production helper from ./db-utils. The helper
  // reads process.env directly, so each case scopes env mutations via withEnv
  // to avoid leaking across tests. Both POSTGRES_SSL and NODE_POSTGRES_SSL are
  // cleared at the start of every case so URL/auto branches are reachable.

  const cleanSslEnv = { POSTGRES_SSL: undefined, NODE_POSTGRES_SSL: undefined };

  test("explicit POSTGRES_SSL=require enables TLS without strict cert check", () => {
    const result = withEnv({ ...cleanSslEnv, POSTGRES_SSL: "require" }, () =>
      resolvePostgresSsl("postgres://u:p@db.example.com:5432/d"),
    );
    expect(result).toEqual({ rejectUnauthorized: false });
  });

  test("explicit POSTGRES_SSL=disable returns false", () => {
    const result = withEnv({ ...cleanSslEnv, POSTGRES_SSL: "disable" }, () =>
      resolvePostgresSsl("postgres://u:p@db.example.com:5432/d"),
    );
    expect(result).toBe(false);
  });

  test("explicit POSTGRES_SSL=verify-full sets rejectUnauthorized: true", () => {
    const result = withEnv({ ...cleanSslEnv, POSTGRES_SSL: "verify-full" }, () =>
      resolvePostgresSsl("postgres://u:p@db.example.com:5432/d"),
    );
    expect(result).toEqual({ rejectUnauthorized: true });
  });

  test("NODE_POSTGRES_SSL env var is also honoured", () => {
    const result = withEnv({ ...cleanSslEnv, NODE_POSTGRES_SSL: "require" }, () =>
      resolvePostgresSsl("postgres://u:p@db.example.com:5432/d"),
    );
    expect(result).toEqual({ rejectUnauthorized: false });
  });

  test("?sslmode=require in URL triggers TLS", () => {
    const result = withEnv(cleanSslEnv, () =>
      resolvePostgresSsl("postgres://u:p@db.railway.app:5432/d?sslmode=require"),
    );
    expect(result).toEqual({ rejectUnauthorized: false });
  });

  test("?ssl=require in URL triggers TLS", () => {
    const result = withEnv(cleanSslEnv, () =>
      resolvePostgresSsl("postgres://u:p@db.railway.app:5432/d?ssl=require"),
    );
    expect(result).toEqual({ rejectUnauthorized: false });
  });

  test("?sslmode=disable in URL disables TLS", () => {
    const result = withEnv(cleanSslEnv, () =>
      resolvePostgresSsl("postgres://u:p@db.railway.app:5432/d?sslmode=disable"),
    );
    expect(result).toBe(false);
  });

  test("non-localhost host with no explicit config auto-requires TLS", () => {
    const result = withEnv(cleanSslEnv, () =>
      resolvePostgresSsl("postgres://u:p@containers-us-west-1.railway.app:5432/d"),
    );
    expect(result).toEqual({ rejectUnauthorized: false });
  });

  test("localhost returns undefined (no SSL)", () => {
    const result = withEnv(cleanSslEnv, () =>
      resolvePostgresSsl("postgres://u:p@localhost:5432/d"),
    );
    expect(result).toBeUndefined();
  });

  test("127.0.0.1 returns undefined (no SSL)", () => {
    const result = withEnv(cleanSslEnv, () =>
      resolvePostgresSsl("postgres://u:p@127.0.0.1:5432/d"),
    );
    expect(result).toBeUndefined();
  });

  test("explicit env wins over URL query param", () => {
    const result = withEnv({ ...cleanSslEnv, POSTGRES_SSL: "require" }, () =>
      resolvePostgresSsl("postgres://u:p@db.railway.app:5432/d?sslmode=disable"),
    );
    // env wins — should be TLS enabled, not disabled
    expect(result).toEqual({ rejectUnauthorized: false });
  });
});

describe("requireEmailVerification", () => {
  // Default-false is the whole point of the flag: an unset env var must leave
  // every observable behaviour identical to the pre-flag deployment.
  const cleanFlagEnv = { AUTH_REQUIRE_EMAIL_VERIFICATION: undefined };

  test("is false when the flag is unset", () => {
    expect(withEnv(cleanFlagEnv, () => requireEmailVerification())).toBe(false);
  });

  for (const value of ["0", "false", "maybe", "", "yes", "on"]) {
    test(`is false for ${JSON.stringify(value)}`, () => {
      expect(
        withEnv({ AUTH_REQUIRE_EMAIL_VERIFICATION: value }, () => requireEmailVerification()),
      ).toBe(false);
    });
  }

  for (const value of ["1", "true", "TRUE ", " True", "  1  "]) {
    test(`is true for ${JSON.stringify(value)}`, () => {
      expect(
        withEnv({ AUTH_REQUIRE_EMAIL_VERIFICATION: value }, () => requireEmailVerification()),
      ).toBe(true);
    });
  }

  test("accepts an explicit env object instead of process.env", () => {
    expect(requireEmailVerification({ AUTH_REQUIRE_EMAIL_VERIFICATION: "1" })).toBe(true);
    expect(requireEmailVerification({})).toBe(false);
  });
});

describe("emailVerificationOptions", () => {
  // better-auth mounts POST /send-verification-email publicly and gates it
  // on nothing but `options.emailVerification?.sendVerificationEmail` being
  // defined. Its unauthenticated branch looks the address up and mails any
  // user whose emailVerified is false — so leaving the key present with
  // sendOnSignUp:false would turn our Resend domain into an open relay on
  // every deployment, flag or no flag.
  const send = async () => {};

  test("omits the block entirely when the flag is unset", () => {
    const options = emailVerificationOptions(send, {});
    expect(options).toEqual({});
    expect("emailVerification" in options).toBe(false);
  });

  test("omits the block for a falsey flag value", () => {
    for (const value of ["0", "false", "", "maybe"]) {
      expect(
        emailVerificationOptions(send, { AUTH_REQUIRE_EMAIL_VERIFICATION: value }),
      ).toEqual({});
    }
  });

  test("defines the block when the flag is on", () => {
    const options = emailVerificationOptions(send, {
      AUTH_REQUIRE_EMAIL_VERIFICATION: "1",
    });
    expect(options.emailVerification).toEqual({
      sendOnSignUp: true,
      autoSignInAfterVerification: true,
      sendVerificationEmail: send,
    });
  });

  test("reads process.env when no env object is given", () => {
    expect(
      withEnv({ AUTH_REQUIRE_EMAIL_VERIFICATION: undefined }, () =>
        emailVerificationOptions(send),
      ),
    ).toEqual({});
    expect(
      withEnv({ AUTH_REQUIRE_EMAIL_VERIFICATION: "1" }, () =>
        "emailVerification" in emailVerificationOptions(send),
      ),
    ).toBe(true);
  });
});

describe("logVerificationLinks", () => {
  // The verification URL embeds a one-shot token that, with
  // autoSignInAfterVerification, is worth a session. Printing it to a
  // service log by default turns the hardening flag into a takeover vector
  // on any deployment whose RESEND_API_KEY was never wired.
  test("is false by default", () => {
    expect(logVerificationLinks({})).toBe(false);
    expect(
      withEnv({ AUTH_LOG_VERIFICATION_LINKS: undefined }, () => logVerificationLinks()),
    ).toBe(false);
  });

  test("needs an explicit opt-in", () => {
    for (const value of ["0", "false", "", "yes", "on"]) {
      expect(logVerificationLinks({ AUTH_LOG_VERIFICATION_LINKS: value })).toBe(false);
    }
    for (const value of ["1", "true", " TRUE "]) {
      expect(logVerificationLinks({ AUTH_LOG_VERIFICATION_LINKS: value })).toBe(true);
    }
  });
});

describe("isAllowedSignupEmail", () => {
  test("allows the platform domain", () => {
    expect(isAllowedSignupEmail(`a${ALLOWED_EMAIL_DOMAIN}`)).toBe(true);
  });

  test("rejects other domains", () => {
    expect(isAllowedSignupEmail("a@gmail.com")).toBe(false);
  });

  test("rejects a lookalike domain that merely contains the suffix", () => {
    expect(isAllowedSignupEmail("a@notabhirupghosh.com")).toBe(false);
  });

  test("preserves today's behaviour for a missing email (not rejected here)", () => {
    // The inline check this replaced was `email && !email.endsWith(...)`, so a
    // missing address fell through to Better Auth's own validation. Keep that.
    expect(isAllowedSignupEmail(undefined)).toBe(true);
    expect(isAllowedSignupEmail("")).toBe(true);
  });
});

describe("verificationEmailHtml", () => {
  test("embeds the verification URL in the anchor", () => {
    const html = verificationEmailHtml("https://neura.abhirupghosh.com/verify?token=abc123");
    expect(html).toContain('href="https://neura.abhirupghosh.com/verify?token=abc123"');
  });

  test("leaves no unexpanded template hole", () => {
    expect(verificationEmailHtml("https://example.com/v")).not.toContain("${");
  });
});

describe("isTrustedOrigin", () => {
  test("allows multi-label Railway preview hosts", () => {
    expect(
      isTrustedOrigin(
        "https://neura-frontend-pr-41.up.railway.app",
        ["https://*.railway.app"]
      )
    ).toBe(true);
  });
});

describe("getMagicLinkFrontendOrigin", () => {
  test("prefers an absolute callbackURL origin", () => {
    const magicLinkUrl =
      "https://neura.abhirupghosh.com/api/auth/callback/magic-link" +
      "?token=abc123&callbackURL=" +
      encodeURIComponent("https://neura-frontend-pr-41.up.railway.app/memories");

    expect(
      getMagicLinkFrontendOrigin(magicLinkUrl, "", ["https://*.railway.app"])
    ).toBe("https://neura-frontend-pr-41.up.railway.app");
  });

  test("falls back to the forwarded origin when callbackURL is relative", () => {
    const magicLinkUrl =
      "https://neura.abhirupghosh.com/api/auth/callback/magic-link?token=abc123&callbackURL=%2Fmemories";

    expect(
      getMagicLinkFrontendOrigin(
        magicLinkUrl,
        "https://neura-frontend-pr-41.up.railway.app",
        ["https://*.railway.app"]
      )
    ).toBe("https://neura-frontend-pr-41.up.railway.app");
  });

  test("ignores an untrusted callbackURL origin", () => {
    const magicLinkUrl =
      "https://neura.abhirupghosh.com/api/auth/callback/magic-link" +
      "?token=abc123&callbackURL=" +
      encodeURIComponent("https://evil.example.com/memories");

    expect(
      getMagicLinkFrontendOrigin(
        magicLinkUrl,
        "https://neura-frontend-pr-41.up.railway.app",
        ["https://*.railway.app"]
      )
    ).toBe("https://neura-frontend-pr-41.up.railway.app");
  });
});
