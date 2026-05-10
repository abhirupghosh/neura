/**
 * Standalone Better Auth server for Neura.
 *
 * Runs on Bun, serves auth API at /api/auth/*, plus a health endpoint.
 * Deployed to Railway alongside PostgreSQL and Redis.
 */

const port = Number(process.env.PORT) || 4000;

function isPostgresUrl(url: string): boolean {
  try {
    const scheme = new URL(url).protocol.replace(":", "");
    return scheme === "postgres" || scheme === "postgresql";
  } catch {
    return false;
  }
}

const VERIFICATION_DDL_MYSQL = `
  CREATE TABLE IF NOT EXISTS verification (
    id VARCHAR(36) NOT NULL PRIMARY KEY,
    identifier VARCHAR(255) NOT NULL,
    value TEXT NOT NULL,
    expiresAt DATETIME NOT NULL,
    createdAt DATETIME NULL DEFAULT CURRENT_TIMESTAMP,
    updatedAt DATETIME NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_verification_identifier (identifier)
  )
`;

const VERIFICATION_DDL_POSTGRES = `
  CREATE TABLE IF NOT EXISTS verification (
    id VARCHAR(36) NOT NULL PRIMARY KEY,
    identifier VARCHAR(255) NOT NULL,
    value TEXT NOT NULL,
    "expiresAt" TIMESTAMP NOT NULL,
    "createdAt" TIMESTAMP NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP NULL DEFAULT CURRENT_TIMESTAMP
  );
  CREATE INDEX IF NOT EXISTS idx_verification_identifier ON verification (identifier);
`;

async function ensureVerificationTable(databaseUrl: string): Promise<void> {
  // Better Auth's MySQL adapter wants ON UPDATE CURRENT_TIMESTAMP semantics on
  // updatedAt; on Postgres there's no equivalent column-level trigger so we
  // accept that updatedAt only reflects the value Better Auth writes itself.
  // That's correct for verification rows (one INSERT, one DELETE) so a trigger
  // would be overkill.
  try {
    if (isPostgresUrl(databaseUrl)) {
      const pg = (await import("pg")) as typeof import("pg");
      const PgPool = pg.default?.Pool ?? pg.Pool;
      const pool = new PgPool({ connectionString: databaseUrl });
      try {
        await pool.query(VERIFICATION_DDL_POSTGRES);
        console.log("[auth] Ensured verification table exists (postgres).");
      } finally {
        await pool.end();
      }
    } else {
      const mysql = await import("mysql2/promise");
      const pool = mysql.createPool(databaseUrl);
      try {
        await pool.query(VERIFICATION_DDL_MYSQL);
        console.log("[auth] Ensured verification table exists (mysql).");
      } finally {
        await pool.end();
      }
    }
  } catch (err) {
    console.error("[auth] Migration warning (continuing anyway):", err);
  }
}

async function main() {
  console.log("[auth] Starting Neura auth server...");
  console.log("[auth] PORT:", port);
  console.log("[auth] BETTER_AUTH_URL:", process.env.BETTER_AUTH_URL || "(not set)");
  console.log("[auth] DATABASE_URL:", process.env.DATABASE_URL ? "(set)" : "(not set)");

  const { auth, frontendOriginStore, trustedOrigins, isTrustedOrigin } = await import("./auth");

  // Auto-create/update database tables on startup.
  // Better Auth requires: user, session, account, verification tables.
  // Our Alembic migrations handle user/session/account, but verification
  // (used by magic link tokens) must be created here.
  await ensureVerificationTable(process.env.DATABASE_URL!);

  Bun.serve({
    port,
    hostname: "0.0.0.0",
    async fetch(request: Request): Promise<Response> {
      const url = new URL(request.url);

      if (url.pathname === "/health") {
        return new Response(JSON.stringify({ status: "ok" }), {
          headers: { "Content-Type": "application/json" },
        });
      }

      if (url.pathname.startsWith("/api/auth")) {
        // Derive the frontend origin from forwarded headers set by the
        // Next.js reverse proxy (see frontend/src/app/api/auth/[...nextauth]/route.ts).
        // Validate against trustedOrigins to prevent URL rewrite attacks.
        const proto = request.headers.get("x-forwarded-proto") || "http";
        const host = request.headers.get("x-forwarded-host");
        let origin = "";
        if (host) {
          const candidate = `${proto}://${host}`;
          if (isTrustedOrigin(candidate, trustedOrigins)) {
            origin = candidate;
          } else {
            console.warn(`[auth] Rejected untrusted x-forwarded-host: ${host}`);
          }
        }

        try {
          return await frontendOriginStore.run(origin, () => auth.handler(request));
        } catch (err) {
          console.error(`[auth] Handler error on ${url.pathname}:`, err);
          return new Response(JSON.stringify({ error: "Internal auth error" }), {
            status: 500,
            headers: { "Content-Type": "application/json" },
          });
        }
      }

      return new Response("Not Found", { status: 404 });
    },
  });

  console.log(`[auth] Neura auth server listening on 0.0.0.0:${port}`);
}

main().catch((err) => {
  console.error("[auth] Fatal startup error:", err);
  process.exit(1);
});
