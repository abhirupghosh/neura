/**
 * Standalone Better Auth server for Neura.
 *
 * Runs on Bun, serves auth API at /api/auth/*, plus a health endpoint.
 * Deployed to Railway alongside PostgreSQL and Redis.
 */

const port = Number(process.env.PORT) || 4000;

async function main() {
  console.log("[auth] Starting Neura auth server...");
  console.log("[auth] PORT:", port);
  console.log("[auth] BETTER_AUTH_URL:", process.env.BETTER_AUTH_URL || "(not set)");
  console.log("[auth] DATABASE_URL:", process.env.DATABASE_URL ? "(set)" : "(not set)");

  const { auth, frontendOriginStore, trustedOrigins, isTrustedOrigin } = await import("./auth");

  // Auto-create/update database tables on startup
  try {
    const mod = await import("better-auth/db");
    const getMigrations = mod.getMigrations || mod.default?.getMigrations;
    if (getMigrations) {
      const { toBeCreated, toBeAdded, runMigrations } = await getMigrations(
        auth.options
      );
      if (toBeCreated.length > 0 || toBeAdded.length > 0) {
        console.log("[auth] Running migrations...", {
          tables: toBeCreated.map(
            (t: { table: string }) => t.table
          ),
          columns: toBeAdded.map(
            (c: { table: string; fields: Record<string, unknown> }) =>
              `${c.table}: ${Object.keys(c.fields).join(", ")}`
          ),
        });
        await runMigrations();
        console.log("[auth] Migrations complete.");
      } else {
        console.log("[auth] Database schema is up to date.");
      }
    } else {
      console.log("[auth] getMigrations not available — run 'bun x auth@latest migrate' manually");
    }
  } catch (err) {
    console.error("[auth] Migration warning (continuing anyway):", err);
  }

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

        return frontendOriginStore.run(origin, () => auth.handler(request));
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
