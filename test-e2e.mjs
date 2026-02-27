#!/usr/bin/env node
/**
 * Puppeteer E2E test for Neura frontend.
 * Tests: login, memories load, chat creation with response.
 */
import puppeteer from "puppeteer";

const BASE = "http://localhost:7891";
const CREDS = { email: "abhirup.ghosh@abhirupghosh.com", password: "neura-admin-2024" };
const TIMEOUT = 15_000;

let browser, page;
let passed = 0;
let failed = 0;

function log(icon, msg) {
  console.log(`${icon}  ${msg}`);
}

async function setup() {
  browser = await puppeteer.launch({
    headless: true,
    args: ["--no-sandbox", "--disable-setuid-sandbox", "--disable-gpu"],
  });
  page = await browser.newPage();
  page.setDefaultTimeout(TIMEOUT);

  // Log console errors from the page
  page.on("console", (msg) => {
    if (msg.type() === "error") {
      console.log(`  [browser error] ${msg.text()}`);
    }
  });

  // Log failed network requests
  page.on("requestfailed", (req) => {
    console.log(`  [network fail] ${req.method()} ${req.url()} - ${req.failure()?.errorText}`);
  });
}

async function test(name, fn) {
  try {
    await fn();
    passed++;
    log("✅", name);
  } catch (err) {
    failed++;
    log("❌", `${name}: ${err.message}`);
  }
}

// ─── Tests ───────────────────────────────────────────────────────────

async function testLogin() {
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle0" });

  // Should see login form
  await page.waitForSelector('input[type="email"]');
  await page.waitForSelector('input[type="password"]');

  // Fill credentials
  await page.type('input[type="email"]', CREDS.email);
  await page.type('input[type="password"]', CREDS.password);

  // Submit
  await Promise.all([
    page.waitForNavigation({ waitUntil: "networkidle0" }),
    page.click('button[type="submit"]'),
  ]);

  // Should be redirected away from login
  const url = page.url();
  if (url.includes("/login") || url.includes("/error")) {
    throw new Error(`Still on login/error page: ${url}`);
  }
  log("  ", `Redirected to: ${url}`);
}

async function testMemoriesLoad() {
  await page.goto(`${BASE}/memories`, { waitUntil: "networkidle0" });

  // Wait for page to render — should show "No memories yet" or memory cards
  const content = await page.content();
  const hasNoMemories = content.includes("No memories yet");
  const hasMemoryCards = (await page.$$('[data-slot="card"]')).length > 0;
  const hasLoadingStuck = content.includes("Loading memories...");

  if (hasLoadingStuck) {
    throw new Error("Page stuck on 'Loading memories...' — API call likely failed");
  }

  if (!hasNoMemories && !hasMemoryCards) {
    throw new Error("Memories page did not render expected content");
  }

  log("  ", hasNoMemories ? "Empty state shown (no memories)" : "Memory cards rendered");
}

async function testMemoryCreate() {
  await page.goto(`${BASE}/memories`, { waitUntil: "networkidle0" });

  // Click "Add Memory" button
  const addBtn = await page.waitForSelector('button:has(svg)', { timeout: 5000 });
  const buttons = await page.$$("button");
  let addMemoryBtn = null;
  for (const btn of buttons) {
    const text = await btn.evaluate((el) => el.textContent);
    if (text?.includes("Add Memory")) {
      addMemoryBtn = btn;
      break;
    }
  }

  if (!addMemoryBtn) throw new Error("Add Memory button not found");
  await addMemoryBtn.click();

  // Wait for dialog
  await page.waitForSelector('[role="dialog"]', { timeout: 5000 });

  // Fill in key and value
  const inputs = await page.$$('[role="dialog"] input');
  const textareas = await page.$$('[role="dialog"] textarea');

  if (inputs.length === 0) throw new Error("No input fields in dialog");

  await inputs[0].type("test_preference");
  if (textareas.length > 0) {
    await textareas[0].type("I prefer TypeScript over JavaScript");
  }

  // Click Save
  const saveButtons = await page.$$('[role="dialog"] button');
  let saveBtn = null;
  for (const btn of saveButtons) {
    const text = await btn.evaluate((el) => el.textContent);
    if (text?.includes("Save")) {
      saveBtn = btn;
      break;
    }
  }

  if (!saveBtn) throw new Error("Save button not found in dialog");
  await saveBtn.click();

  // Wait for dialog to close and page to update
  await page.waitForFunction(
    () => !document.querySelector('[role="dialog"]'),
    { timeout: 5000 }
  );

  // Verify memory appears on page
  await page.waitForFunction(
    () => document.body.innerText.includes("test_preference"),
    { timeout: 5000 }
  );

  log("  ", "Memory 'test_preference' created and visible on page");
}

async function testChatCreateAndResponse() {
  await page.goto(`${BASE}/chat`, { waitUntil: "networkidle0" });

  // Should see the empty chat state
  const content = await page.content();
  if (!content.includes("Chat with Neura") && !content.includes("Message Neura")) {
    throw new Error("Chat page did not render expected content");
  }

  // Monitor SSE and API responses
  page.on("response", (res) => {
    const url = res.url();
    if (url.includes("/api/chat")) {
      console.log(`  [response] ${res.status()} ${url}`);
    }
  });

  // Type a message
  const textarea = await page.waitForSelector("textarea");
  await textarea.type("Hello from Puppeteer test!");

  // Press Enter to send (Shift+Enter is newline, Enter sends)
  await textarea.press("Enter");

  // Wait for user message to appear
  await page.waitForFunction(
    () => document.body.innerText.includes("Hello from Puppeteer test!"),
    { timeout: 10000 }
  );

  log("  ", "User message sent and visible");

  // Wait for assistant response from real agent — look for the streaming indicator to disappear
  // and some substantial content to appear after the user message
  await page.waitForFunction(
    () => {
      const text = document.body.innerText;
      // The response should contain more than just the user message
      // Check that there's content after "Hello from Puppeteer test!" that isn't just loading
      const hasUserMsg = text.includes("Hello from Puppeteer test!");
      const hasLoading = text.includes("Thinking");
      // Look for any substantial assistant response (more than 20 chars of new content)
      const parts = text.split("Hello from Puppeteer test!");
      const afterMsg = parts.length > 1 ? parts[parts.length - 1] : "";
      return hasUserMsg && !hasLoading && afterMsg.trim().length > 20;
    },
    { timeout: 120000 }
  );

  log("  ", "Assistant response received from Neura agent");
}

// ─── Main ────────────────────────────────────────────────────────────

async function main() {
  console.log("\n🧪 Neura E2E Tests\n");

  await setup();

  await test("Login with valid credentials", testLogin);
  await test("Memories page loads", testMemoriesLoad);
  await test("Create a memory entry", testMemoryCreate);
  await test("Chat: send message and receive response", testChatCreateAndResponse);

  console.log(`\n📊 Results: ${passed} passed, ${failed} failed\n`);

  await browser.close();
  process.exit(failed > 0 ? 1 : 0);
}

main().catch((err) => {
  console.error("Fatal:", err);
  browser?.close();
  process.exit(1);
});
