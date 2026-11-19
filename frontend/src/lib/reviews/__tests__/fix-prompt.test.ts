import { afterEach, describe, expect, it, vi } from "vitest";

import { copyText, findingLocation, fixPromptForFinding, fixPromptForFindings } from "../fix-prompt";
import { loadReviewedFiles, reviewedFilesKey, saveReviewedFiles } from "../reviewed-files";

const base = {
  severity: "P1",
  title: "Mail fetches have no cap",
  path: "apps/api/imap/client.py",
  start_line: 255,
  end_line: 259,
  status: "open",
  fix_prompt: "Enforce the byte limit while reading the response.",
  body: "fetch reads the whole body.",
};

describe("fix prompts", () => {
  it("uses the reviewer's fix prompt for one finding", () => {
    const text = fixPromptForFinding(base, { repo: "o/r", number: 7 });
    expect(text).toBe(
      [
        "Fix this code review finding in o/r#7.",
        "",
        "[P1] Mail fetches have no cap (apps/api/imap/client.py:255-259)",
        "",
        "Enforce the byte limit while reading the response.",
      ].join("\n")
    );
  });

  it("falls back to title and body without a fix prompt", () => {
    expect(fixPromptForFinding({ ...base, fix_prompt: "" })).toContain(
      "Mail fetches have no cap\n\nfetch reads the whole body."
    );
    expect(findingLocation({ path: "a.py", start_line: 3, end_line: 3 })).toBe("a.py:3");
  });

  it("numbers several unresolved findings, most severe first, and skips resolved", () => {
    const text = fixPromptForFindings([
      { ...base, severity: "P2", title: "Second" },
      { ...base, severity: "P0", title: "First" },
      { ...base, title: "Fixed already", status: "fixed" },
    ]);
    expect(text.startsWith("Fix these 2 code review findings.")).toBe(true);
    expect(text.indexOf("1. [P0] First")).toBeGreaterThan(0);
    expect(text.indexOf("2. [P2] Second")).toBeGreaterThan(text.indexOf("1. [P0] First"));
    expect(text).not.toContain("Fixed already");
    expect(fixPromptForFindings([{ ...base, status: "dismissed" }])).toBe("");
  });
});

describe("copyText", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("writes a string and reports failures", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    expect(await copyText("hello")).toBe(true);
    expect(writeText).toHaveBeenCalledWith("hello");
    writeText.mockRejectedValueOnce(new Error("blocked"));
    expect(await copyText("x")).toBe(false);
    expect(await copyText("")).toBe(false);
  });

  it("awaits a pending prompt when ClipboardItem is unavailable", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    vi.stubGlobal("ClipboardItem", undefined);
    expect(await copyText(Promise.resolve("later"))).toBe(true);
    expect(writeText).toHaveBeenCalledWith("later");
  });
});

describe("reviewed files", () => {
  afterEach(() => window.localStorage.clear());

  it("round-trips marks per repo, PR and head", () => {
    const key = reviewedFilesKey("O/R", 7, "abc");
    expect(key).toBe("neura.reviews.reviewed-files.v1:o/r#7@abc");
    saveReviewedFiles(key, new Set(["b.ts", "a.ts"]));
    expect([...loadReviewedFiles(key)]).toEqual(["a.ts", "b.ts"]);
    expect(loadReviewedFiles(reviewedFilesKey("o/r", 7, "def")).size).toBe(0);
    saveReviewedFiles(key, new Set());
    expect(window.localStorage.getItem(key)).toBeNull();
  });

  it("ignores corrupt storage", () => {
    window.localStorage.setItem("k", "{not json");
    expect(loadReviewedFiles("k").size).toBe(0);
    window.localStorage.setItem("k", JSON.stringify(["a", 3]));
    expect([...loadReviewedFiles("k")]).toEqual(["a"]);
  });
});
