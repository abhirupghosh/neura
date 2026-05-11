/**
 * Lightweight database URL helpers with no side effects.
 * Extracted so tests can import these without triggering the pool constructor.
 */

/**
 * Returns true when `url` uses any postgres:// scheme variant.
 *
 * `protocol` includes the trailing colon (e.g. `"postgresql+asyncpg:"`).
 * `startsWith("postgres")` matches `"postgres:"`, `"postgresql:"`, and
 * dialect-prefixed forms like `"postgresql+asyncpg:"` that the Python
 * backend uses — so a copy-pasted asyncpg URL still selects the pg pool.
 */
export function isPostgresUrl(url: string): boolean {
  try {
    return new URL(url).protocol.startsWith("postgres");
  } catch {
    return false;
  }
}

/**
 * Resolve the ``ssl`` option for node-postgres (``pg``) Pool construction.
 *
 * Three-tier resolution mirrors the Python backend's ``Settings.postgres_ssl_mode``:
 *   1. Explicit ``POSTGRES_SSL`` (or ``NODE_POSTGRES_SSL``) env var.
 *   2. ``?sslmode=`` / ``?ssl=`` query param on the connection URL.
 *   3. Auto: ``{ rejectUnauthorized: false }`` for non-localhost hosts so
 *      Railway's self-signed cert is accepted without a CA bundle; ``undefined``
 *      (no SSL) for local development.
 */
export function resolvePostgresSsl(
  databaseUrl: string,
): boolean | { rejectUnauthorized: boolean } | undefined {
  const explicit = process.env.POSTGRES_SSL || process.env.NODE_POSTGRES_SSL;
  if (explicit) {
    if (explicit === "disable") return false;
    return { rejectUnauthorized: explicit === "verify-full" || explicit === "verify-ca" };
  }
  try {
    const parsed = new URL(databaseUrl);
    const sslMode = parsed.searchParams.get("sslmode") || parsed.searchParams.get("ssl");
    if (sslMode) {
      if (sslMode === "disable") return false;
      return { rejectUnauthorized: sslMode === "verify-full" || sslMode === "verify-ca" };
    }
    const host = parsed.hostname;
    if (host && host !== "localhost" && host !== "127.0.0.1" && host !== "::1") {
      return { rejectUnauthorized: false };
    }
  } catch {
    // Malformed URL — fall through to no SSL.
  }
  return undefined;
}
