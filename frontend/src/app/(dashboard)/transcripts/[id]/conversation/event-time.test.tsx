/**
 * `EventTime` exists for one reason: the first paint has to be identical on
 * the server and on the client. So the assertions are about what the markup
 * does NOT contain — no date, no "ago", no dependence on the process
 * timezone — rather than about a particular wall-clock string.
 */

import React from "react";
import { afterEach, describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";

import { EventTime, formatEventTimeUtc } from "./event-time";

const ISO = "2026-06-02T17:30:03Z";
const ORIGINAL_TZ = process.env.TZ;

afterEach(() => {
  process.env.TZ = ORIGINAL_TZ;
});

describe("formatEventTimeUtc", () => {
  it("formats the instant in UTC, not in the process timezone", () => {
    expect(formatEventTimeUtc(ISO)).toBe("17:30:03");
  });

  it("returns null for a missing or unparseable instant", () => {
    expect(formatEventTimeUtc(null)).toBeNull();
    expect(formatEventTimeUtc(undefined)).toBeNull();
    expect(formatEventTimeUtc("not a date")).toBeNull();
  });
});

describe("EventTime", () => {
  it("renders a bare HH:MM:SS with no relative or locale date text", () => {
    const html = renderToString(<EventTime iso={ISO} />);
    expect(html).toMatch(/\d{2}:\d{2}:\d{2}/);
    expect(html).not.toContain("/2026");
    expect(html).not.toContain("ago");
  });

  it("renders the same pre-mount string under two different timezones", () => {
    process.env.TZ = "UTC";
    const utc = renderToString(<EventTime iso={ISO} />);
    process.env.TZ = "Asia/Kolkata";
    const kolkata = renderToString(<EventTime iso={ISO} />);
    expect(kolkata).toBe(utc);
  });

  it("carries the machine-readable instant and a full date in the title", () => {
    const html = renderToString(<EventTime iso={ISO} />);
    // The server renderer spells the attribute `dateTime`; the DOM
    // normalises it to `datetime` on the client. Either is machine-readable.
    expect(html).toMatch(/datetime="2026-06-02T17:30:03\.000Z"/i);
    expect(html).toMatch(/title="[^"]*2026[^"]*"/);
  });

  it("renders nothing without an instant", () => {
    expect(renderToString(<EventTime iso={null} />)).toBe("");
    expect(renderToString(<EventTime iso="not a date" />)).toBe("");
  });
});
