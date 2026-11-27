/**
 * An empty inbox leads with the heading. Status and form stay out of the
 * way until there is a row to narrow, or a filter is already on.
 */

import React, { act } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

vi.mock("@/lib/api/website-inquiries", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/website-inquiries")>();
  return {
    ...actual,
    useWebsiteInquiries: () => ({
      data: { inquiries: [], total: 0, next_offset: null },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: () => Promise.resolve(),
    }),
    useWebsiteInquiry: () => ({
      data: undefined,
      error: undefined,
      isLoading: false,
    }),
  };
});

import InquiriesPage from "./page";

let root: Root | null = null;
let host: HTMLDivElement | null = null;

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
});

describe("Inquiries filters", () => {
  it("leads the empty page with the heading and hides unused filters", async () => {
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(<InquiriesPage />);
    });

    expect(host.querySelector("[aria-label='Status']")).toBeNull();
    expect(host.querySelector("[aria-label='Form']")).toBeNull();
    expect(host.textContent).not.toContain("bg-primary-strong");
    expect(host.querySelector("[class*='bg-primary-strong']")).toBeNull();

    const empty = host.querySelector("[data-slot='empty-state']");
    const emptyClasses = empty?.className.split(/\s+/) ?? [];
    expect(emptyClasses).not.toContain("flex-1");
    expect(emptyClasses).not.toContain("justify-center");
    expect(emptyClasses).not.toContain("border");
    expect(emptyClasses).toContain("py-0");
    const heading = empty?.querySelector("h3");
    expect(heading?.textContent).toContain("No inquiries yet");
    const headingTokens = heading?.className.split(/\s+/) ?? [];
    expect(headingTokens).toContain("text-h5");
    expect(headingTokens).not.toContain("text-h3");
    const header = host.querySelector("header");
    const headerTokens = header?.className.split(/\s+/) ?? [];
    expect(headerTokens).toContain("border-foreground/70");
    expect(headerTokens).not.toContain("border-border");
    const blurb = Array.from(host.querySelectorAll("p")).find((node) =>
      node.textContent?.includes("newest first"),
    );
    expect(blurb?.className.split(/\s+/)).toContain("text-foreground");
    const formLink = host.querySelector("a[href='https://abhirupghosh.com/book-a-demo']");
    expect(formLink?.textContent).toBe("Open the form");
    const formTokens = formLink?.className.split(/\s+/) ?? [];
    expect(formTokens).toContain("h-8");
    const sentence = Array.from(host.querySelectorAll("span")).find((node) =>
      node.textContent?.includes("The form is live"),
    );
    expect(sentence?.className.split(/\s+/)).toContain("text-foreground");
    expect(sentence?.querySelector("a")).toBeNull();
  });
});
