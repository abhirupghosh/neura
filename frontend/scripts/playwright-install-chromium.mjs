#!/usr/bin/env node
/**
 * Install Playwright Chromium with an Ubuntu 26.04 host workaround.
 *
 * Playwright ≤1.59 hard-fails on ubuntu26.04-x64 ("does not support chromium").
 * PLAYWRIGHT_HOST_PLATFORM_OVERRIDE forces the ubuntu24.04-x64 browser build,
 * which runs fine on 26.04. See microsoft/playwright#40117.
 *
 * No-op override on already-supported hosts.
 */
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { release } from "node:os";

function ubuntuMajor() {
  try {
    const osRelease = readFileSync("/etc/os-release", "utf8");
    const id = /(?:^|\n)ID=(.+)/.exec(osRelease)?.[1]?.replaceAll('"', "");
    const ver = /(?:^|\n)VERSION_ID=(.+)/.exec(osRelease)?.[1]?.replaceAll('"', "");
    if (id === "ubuntu" && ver) return parseInt(ver, 10);
  } catch {
    /* ignore */
  }
  // fallback: kernel string sometimes carries nothing useful
  void release;
  return null;
}

const major = ubuntuMajor();
const env = { ...process.env };
if (major != null && major >= 26 && !env.PLAYWRIGHT_HOST_PLATFORM_OVERRIDE) {
  const arch = process.arch === "arm64" ? "arm64" : "x64";
  env.PLAYWRIGHT_HOST_PLATFORM_OVERRIDE = `ubuntu24.04-${arch}`;
  console.log(
    `[e2e:install] Ubuntu ${major} detected — using PLAYWRIGHT_HOST_PLATFORM_OVERRIDE=${env.PLAYWRIGHT_HOST_PLATFORM_OVERRIDE}`,
  );
}

const result = spawnSync(
  "npx",
  ["playwright", "install", "chromium", ...process.argv.slice(2)],
  { stdio: "inherit", env, shell: process.platform === "win32" },
);

process.exit(result.status ?? 1);
