/**
 * Pins the review viewports and the five-group cap.
 * Run from frontend/: node --test scripts/__tests__/ui-review-plan.test.mjs
 */
import assert from "node:assert/strict";
import test from "node:test";

import { GROUPS, VIEWPORTS, reviewPrompt, shotsPlanned } from "../ui-review-plan.mjs";

test("viewports are the iPhone 17 and the 14-inch MacBook Pro", () => {
  assert.deepEqual(
    VIEWPORTS.map((viewport) => [viewport.id, viewport.width, viewport.height, viewport.deviceScaleFactor]),
    [
      ["iphone-17", 402, 874, 1],
      ["macbook-pro-14", 1512, 982, 1],
    ],
  );
  assert.equal(VIEWPORTS[0].isMobile, true);
  assert.equal(VIEWPORTS[1].isMobile, false);
});

test("review stays inside five groups", () => {
  assert.equal(GROUPS.length, 5);
  assert.deepEqual(
    GROUPS.map((group) => group.id),
    ["account", "work", "code", "reading", "network"],
  );
  for (const group of GROUPS) {
    assert.ok(group.surfaces.length >= 2, group.id);
    for (const item of group.surfaces) {
      assert.ok(item.expects.length > 20, item.id);
      assert.ok(item.route.startsWith("/"), item.id);
    }
  }
});

test("phone-only shell nav is not shot twice", () => {
  const shots = shotsPlanned();
  const shell = shots.filter((shot) => shot.surface === "shell-nav");
  assert.deepEqual(shell.map((shot) => shot.viewport), ["iphone-17"]);
  const login = shots.filter((shot) => shot.surface === "login");
  assert.equal(login.length, 2);
});

test("a group prompt points at the manifest and forbids browsing", () => {
  const prompt = reviewPrompt("network", "/tmp/neura-ui-review/latest/manifest.json");
  assert.match(prompt, /\/tmp\/neura-ui-review\/latest\/manifest\.json/);
  assert.match(prompt, /network/);
  assert.match(prompt, /Do not browse the app/);
  assert.throws(() => reviewPrompt("nope", "/tmp/x"), /unknown review group/);
});
