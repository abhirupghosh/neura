#!/usr/bin/env node
/**
 * Capture one deterministic frame per surface at the iPhone 17 and
 * MacBook Pro 14 viewports, then write a manifest a reviewer can read
 * without opening the app.
 *
 *   cd frontend && bun run ui:review-shots
 *
 * Writes /tmp/neura-ui-review/<stamp>/manifest.json and points
 * /tmp/neura-ui-review/latest at that directory. Prints one review
 * prompt per group. Pass a prompt to a single subagent with the manifest
 * path. Five groups is the whole pass.
 *
 * UI_REVIEW_BASE_URL  reuse a running frontend (no server is started)
 * UI_REVIEW_OUT       parent directory (default /tmp/neura-ui-review)
 * UI_REVIEW_PORT      port for the dev server this script starts (7921)
 * UI_REVIEW_ONLY      comma-separated surface ids to recapture
 * UI_REVIEW_MERGE=1   write those shots into /tmp/neura-ui-review/latest
 */
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { access, mkdir, readFile, rm, symlink, writeFile } from "node:fs/promises";
import path from "node:path";
import { chromium } from "playwright";

import { FROZEN_AT, GROUPS, VIEWPORTS, reviewPrompt } from "./ui-review-plan.mjs";

const OUT_ROOT = process.env.UI_REVIEW_OUT || "/tmp/neura-ui-review";
const PORT = process.env.UI_REVIEW_PORT || "7921";
const baseURL = process.env.UI_REVIEW_BASE_URL || `http://127.0.0.1:${PORT}`;

const SESSION = {
  session: {
    id: "ui-review",
    userId: "user-ui-review",
    expiresAt: "2099-01-01T00:00:00.000Z",
  },
  user: {
    id: "user-ui-review",
    email: "ui-review@abhirupghosh.com",
    name: "Ada Review",
  },
};

/** Selectors that mean the synthetic content is on screen, not the loading shell. */
const CONTENT_READY = {
  "session-fixture": "[data-testid='conversation-prompt-card']",
  "pr-fixture": "text=src/identity/resolve.ts",
  // Phone cards stay mounted under `sm:hidden`, so the first match is hidden
  // on a laptop. `visible=true` waits for the roster the viewport actually shows.
  sales: "text=Northwind Logistics >> visible=true",
};

const FIXTURE_PR_FILES = {
  files: [
    {
      filename: "src/identity/resolve.ts",
      status: "modified",
      additions: 3,
      deletions: 1,
      changes: 4,
      patch:
        "@@ -1,3 +1,5 @@\n export function resolve(id) {\n-  return null;\n+  if (!id) return null;\n+  return lookup(id);\n }\n",
    },
  ],
  has_more: false,
  head_sha: "fixture-head",
};

function stamp() {
  return new Date().toISOString().replace(/[:.]/g, "-");
}

async function waitForHttp(url, timeoutMs) {
  const start = Date.now();
  let last = "no response";
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await fetch(url, { redirect: "manual" });
      if (res.status < 500) return;
      last = `status ${res.status}`;
    } catch (err) {
      last = err instanceof Error ? err.message : String(err);
    }
    await new Promise((resolve) => setTimeout(resolve, 400));
  }
  throw new Error(`frontend did not answer ${url} (${last})`);
}

function startDevServer(logPath) {
  const child = spawn(
    "bun",
    ["run", "dev", "--hostname", "127.0.0.1", "--port", PORT],
    {
      cwd: path.resolve(import.meta.dirname, ".."),
      detached: true,
      env: {
        ...process.env,
        BACKEND_URL: process.env.BACKEND_URL || "http://127.0.0.1:7892",
        NEXTAUTH_SECRET: process.env.NEXTAUTH_SECRET || "dev-secret-for-testing",
        // Review shots show the dev roster. A live source stays on its skeleton
        // when the proxy is stubbed, and an empty sales page is not the surface.
        NEXT_PUBLIC_SALES_DATA_SOURCE: "mock",
      },
      stdio: ["ignore", "pipe", "pipe"],
    },
  );
  const chunks = [];
  const keep = (buf) => {
    chunks.push(buf);
    if (chunks.length > 40) chunks.shift();
  };
  child.stdout?.on("data", keep);
  child.stderr?.on("data", keep);
  child.once("exit", () => {
    writeFile(logPath, Buffer.concat(chunks)).catch(() => {});
  });
  return child;
}

function stopDevServer(child) {
  if (!child?.pid) return;
  try {
    process.kill(-child.pid, "SIGTERM");
  } catch {
    child.kill("SIGTERM");
  }
}

async function prepare(context, authed) {
  if (authed) {
    await context.addCookies([
      {
        name: "better-auth.session_token",
        value: "ui-review-fixture",
        url: baseURL,
      },
    ]);
  }
  await context.addInitScript(() => {
    try {
      localStorage.setItem("neura-theme", "light");
    } catch {
      /* storage can be blocked; the theme query still wins */
    }
    const style = document.createElement("style");
    style.setAttribute("data-ui-review", "hide-next");
    style.textContent =
      "nextjs-portal,[data-nextjs-toast],[data-next-badge]{display:none !important}";
    (document.head || document.documentElement).appendChild(style);
  });
  await context.route("**/api/auth/**", (route) => {
    if (route.request().url().includes("get-session")) {
      return route.fulfill({
        contentType: "application/json",
        body: JSON.stringify(authed ? SESSION : null),
      });
    }
    return route.fulfill({ contentType: "application/json", body: "{}" });
  });
  await context.route("**/api/proxy/**", (route) => {
    const url = route.request().url();
    if (/\/prs\/[^/]+\/[^/]+\/\d+\/files(?:\?|$)/.test(url)) {
      return route.fulfill({
        contentType: "application/json",
        body: JSON.stringify(FIXTURE_PR_FILES),
      });
    }
    return route.fulfill({ contentType: "application/json", body: "{}" });
  });
}

async function settle(page) {
  await page.evaluate(async () => {
    await document.fonts.ready;
    await new Promise((resolve) =>
      requestAnimationFrame(() => requestAnimationFrame(resolve)),
    );
    await new Promise((resolve) => setTimeout(resolve, 500));
  });
}

async function measure(page) {
  return page.evaluate(() => {
    const doc = document.documentElement;
    const main = document.querySelector("main");
    const overflowX =
      doc.scrollWidth > doc.clientWidth + 1 ||
      (main ? main.scrollWidth > main.clientWidth + 1 : false);
    return {
      overflowX,
      title: document.title,
      url: `${location.pathname}${location.search}`,
    };
  });
}

const installedClocks = new WeakSet();

async function shoot(page, item, file) {
  if (installedClocks.has(page)) {
    await page.clock.setFixedTime(new Date(FROZEN_AT));
  } else {
    await page.clock.install({ time: new Date(FROZEN_AT) });
    installedClocks.add(page);
  }
  const sessionReady =
    item.auth === false
      ? null
      : page.waitForResponse((res) => res.url().includes("get-session"), { timeout: 4_000 });
  await page.goto(item.route, { waitUntil: "domcontentloaded" });
  if (sessionReady) await sessionReady.catch(() => {});
  await page
    .locator("main, form, [data-testid='transcripts-ia-fixture'], [data-testid='transcript-preview'], [data-testid='pr-companion-state-fixture']")
    .first()
    .waitFor({ state: "visible", timeout: 20_000 })
    .catch(() => {});
  // These three paint a shell before their content. A shot of that shell
  // (empty virtualizer, "Loading diff", sales skeleton) is not the surface.
  const content = CONTENT_READY[item.id];
  if (content) {
    await page.locator(content).first().waitFor({ state: "visible", timeout: 25_000 });
  }
  await settle(page);
  if (item.openNav) {
    const trigger = page.getByTestId("mobile-nav-trigger");
    await trigger.waitFor({ state: "visible" });
    await trigger.click({ force: true, timeout: 8_000 });
    await page.getByTestId("mobile-sidebar-content").waitFor({ state: "visible" });
    await settle(page);
  }
  await page.addStyleTag({
    content:
      "nextjs-portal,[data-nextjs-toast],[data-next-badge]{display:none !important} *,*::before,*::after{animation:none !important;transition:none !important;caret-color:transparent !important}",
  });
  const facts = await measure(page);
  await page.screenshot({ path: file, animations: "disabled", caret: "hide" });
  return facts;
}

function contextOptions(viewport) {
  return {
    baseURL,
    viewport: { width: viewport.width, height: viewport.height },
    deviceScaleFactor: viewport.deviceScaleFactor,
    isMobile: viewport.isMobile,
    hasTouch: viewport.hasTouch,
    userAgent: viewport.userAgent,
    locale: "en-US",
    timezoneId: "UTC",
    colorScheme: "light",
    reducedMotion: "reduce",
    ignoreHTTPSErrors: true,
  };
}

async function browserExecutable() {
  if (process.env.UI_REVIEW_BROWSER) return process.env.UI_REVIEW_BROWSER;
  for (const candidate of ["/usr/bin/google-chrome-stable", "/usr/bin/chromium"]) {
    try {
      await access(candidate);
      return candidate;
    } catch {
      /* try the next browser */
    }
  }
  return undefined;
}

async function main() {
  const only = new Set(
    (process.env.UI_REVIEW_ONLY || "")
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean),
  );
  const merge = process.env.UI_REVIEW_MERGE === "1";
  const latestLink = path.join(OUT_ROOT, "latest");
  const runDir = merge ? latestLink : path.join(OUT_ROOT, stamp());
  if (!merge) await mkdir(runDir, { recursive: true });
  const ownServer = !process.env.UI_REVIEW_BASE_URL;
  const server = ownServer ? startDevServer(path.join(runDir, "dev.log")) : null;
  const executablePath = await browserExecutable();
  let browser;
  const shots = [];
  try {
    browser = await chromium.launch({
      headless: true,
      executablePath,
      args: ["--no-sandbox", "--disable-dev-shm-usage"],
    });
    if (ownServer) await waitForHttp(baseURL, 120_000);
    for (const viewport of VIEWPORTS) {
      const authed = await browser.newContext(contextOptions(viewport));
      const anon = await browser.newContext(contextOptions(viewport));
      await prepare(authed, true);
      await prepare(anon, false);
      const authedPage = await authed.newPage();
      const anonPage = await anon.newPage();
      for (const group of GROUPS) {
        for (const item of group.surfaces) {
          const allowed = item.viewports ?? VIEWPORTS.map((entry) => entry.id);
          if (!allowed.includes(viewport.id)) continue;
          if (only.size && !only.has(item.id)) continue;
          const file = path.join(runDir, `${group.id}__${item.id}__${viewport.id}.png`);
          const page = item.auth === false ? anonPage : authedPage;
          let facts = { overflowX: null, title: "", url: "" };
          let error = null;
          try {
            facts = await shoot(page, item, file);
          } catch (err) {
            error = err instanceof Error ? err.message : String(err);
          }
          shots.push({
            group: group.id,
            surface: item.id,
            viewport: viewport.id,
            route: item.route,
            expects: item.expects,
            file,
            overflowX: facts.overflowX,
            title: facts.title,
            landed: facts.url,
            error,
          });
        }
      }
      await authed.close();
      await anon.close();
    }
  } finally {
    if (browser) await browser.close();
    if (server) stopDevServer(server);
  }

  let manifestShots = [];
  for (const shot of shots) {
    let sha256 = null;
    let bytes = null;
    if (!shot.error) {
      const buf = await readFile(shot.file);
      bytes = buf.length;
      sha256 = createHash("sha256").update(buf).digest("hex");
    }
    manifestShots.push({ ...shot, bytes, sha256 });
  }

  if (merge) {
    const previous = JSON.parse(await readFile(path.join(runDir, "manifest.json"), "utf8"));
    const fresh = new Set(
      manifestShots.map((shot) => `${shot.group}:${shot.surface}:${shot.viewport}`),
    );
    const kept = previous.groups
      .flatMap((group) => group.shots)
      .filter((shot) => !fresh.has(`${shot.group}:${shot.surface}:${shot.viewport}`));
    manifestShots = [...kept, ...manifestShots];
  }

  const pairs = new Map();
  for (const shot of manifestShots) {
    const key = `${shot.group}:${shot.surface}`;
    const list = pairs.get(key) ?? [];
    list.push(shot);
    pairs.set(key, list);
  }
  const identical = [];
  for (const [key, list] of pairs) {
    if (list.length < 2) continue;
    const hashes = list.map((shot) => shot.sha256).filter(Boolean);
    if (hashes.length >= 2 && new Set(hashes).size === 1) identical.push(key);
  }

  const manifest = {
    frozenAt: FROZEN_AT,
    theme: "light",
    motion: "reduced",
    baseURL,
    data: "Live routes stub /api/proxy to {}. An empty list there is the stub. Routes under reading are synthetic fixtures and should show content.",
    viewports: VIEWPORTS.map((viewport) => ({
      id: viewport.id,
      label: viewport.label,
      width: viewport.width,
      height: viewport.height,
      deviceScaleFactor: viewport.deviceScaleFactor,
    })),
    identicalPairs: identical,
    groups: GROUPS.map((group) => ({
      id: group.id,
      title: group.title,
      prompt: reviewPrompt(group.id, path.join(OUT_ROOT, "latest", "manifest.json")),
      shots: manifestShots.filter((shot) => shot.group === group.id),
    })),
  };

  const manifestPath = path.join(runDir, "manifest.json");
  await writeFile(manifestPath, JSON.stringify(manifest, null, 2));
  if (!merge) {
    await rm(latestLink, { force: true });
    await symlink(runDir, latestLink);
  }

  console.log(`manifest ${manifestPath}`);
  for (const group of manifest.groups) {
    const failed = group.shots.filter((shot) => shot.error).length;
    console.log(`group ${group.id} shots ${group.shots.length} failed ${failed}`);
  }
  if (identical.length) {
    console.error(`identical phone and laptop shots: ${identical.join(", ")}`);
    process.exitCode = 1;
  }
  const failedShots = manifestShots.filter((shot) => shot.error);
  if (failedShots.length) {
    for (const shot of failedShots) {
      console.error(`fail ${shot.surface} ${shot.viewport}: ${shot.error}`);
    }
    process.exitCode = 1;
  }
}

main().catch((err) => {
  console.error(err instanceof Error ? err.message : err);
  process.exit(1);
});
