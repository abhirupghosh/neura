#!/usr/bin/env node
import puppeteer from "puppeteer";

const BASE = "http://localhost:7891";

async function main() {
  const browser = await puppeteer.launch({
    headless: true,
    args: ["--no-sandbox", "--disable-setuid-sandbox", "--disable-gpu"],
  });
  const page = await browser.newPage();
  page.setDefaultTimeout(120_000);

  // Log all console messages
  page.on("console", (msg) => console.log(`  [console.${msg.type()}] ${msg.text()}`));
  page.on("requestfailed", (req) => console.log(`  [FAIL] ${req.method()} ${req.url()} - ${req.failure()?.errorText}`));
  page.on("response", (res) => {
    if (res.url().includes("/api/")) {
      console.log(`  [${res.status()}] ${res.url()}`);
    }
  });

  // Login
  console.log("1. Logging in...");
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle0" });
  await page.type('input[type="email"]', "abhirup.ghosh@abhirupghosh.com");
  await page.type('input[type="password"]', "neura-admin-2024");
  await Promise.all([
    page.waitForNavigation({ waitUntil: "networkidle0" }),
    page.click('button[type="submit"]'),
  ]);
  console.log(`   Logged in, at: ${page.url()}`);

  // Go to chat
  console.log("2. Going to chat...");
  await page.goto(`${BASE}/chat`, { waitUntil: "networkidle0" });

  // Send first message
  console.log("3. Sending first message...");
  const textarea = await page.waitForSelector("textarea");
  await textarea.type("Hello Neura");
  await textarea.press("Enter");

  // Wait for response
  await page.waitForFunction(
    () => {
      const els = document.querySelectorAll('[class*="prose"]');
      return els.length >= 1;
    },
    { timeout: 120000 }
  );
  console.log("   First response received");

  // Wait a moment
  await new Promise(r => setTimeout(r, 2000));

  // Send follow-up
  console.log("4. Sending follow-up message...");
  const textarea2 = await page.waitForSelector("textarea:not([disabled])");
  await textarea2.type("What is 2+2?");
  await textarea2.press("Enter");

  // Wait for second response
  console.log("   Waiting for follow-up response...");
  try {
    await page.waitForFunction(
      () => {
        const text = document.body.innerText;
        return text.includes("4") || text.includes("four") || text.includes("Error");
      },
      { timeout: 120000 }
    );

    const bodyText = await page.evaluate(() => document.body.innerText);
    if (bodyText.includes("Error")) {
      console.log("   ❌ ERROR found in page:");
      const errorLines = bodyText.split("\n").filter(l => l.includes("Error"));
      errorLines.forEach(l => console.log(`      ${l}`));
    } else {
      console.log("   ✅ Follow-up response received successfully");
    }
  } catch (e) {
    console.log(`   ❌ Timed out: ${e.message}`);
    const bodyText = await page.evaluate(() => document.body.innerText);
    console.log("   Page content (last 500 chars):", bodyText.slice(-500));
  }

  await browser.close();
}

main().catch(e => { console.error("Fatal:", e); process.exit(1); });
