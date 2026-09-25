import { describe, expect, it } from "vitest";

import { draftLocation, NO_FILE_LABEL } from "../_components/insights/insight-meta";

describe("draftLocation", () => {
  it("uses the contract's target_path", () => {
    expect(draftLocation({ target: "claude_rule", target_path: ".claude/rules/x.md" }, "null_handling")).toBe(
      ".claude/rules/x.md",
    );
  });

  it("shows the note when target_path is null (a prompt habit)", () => {
    expect(
      draftLocation({ target: "prompt_habit", target_path: null, note: "No file: use it as a prompt habit." }, "tests_missing"),
    ).toBe("No file: use it as a prompt habit.");
    expect(draftLocation({ target: "prompt_habit", target_path: null }, "tests_missing")).toBe(NO_FILE_LABEL);
  });

  it("falls back to the conventional guess only when target_path is missing", () => {
    expect(draftLocation({ target: "claude_rule" }, "null_handling")).toBe(".claude/rules/null-handling.md");
    expect(draftLocation({ target: "prompt_habit" }, "null_handling")).toBe(NO_FILE_LABEL);
    expect(draftLocation(undefined, "error_handling")).toBe(".claude/rules/error-handling.md");
  });
});
