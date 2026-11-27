import { describe, expect, it } from "vitest";
import pierreLight from "@pierre/theme/pierre-light";

import {
  DIFF_ADDITION_INK,
  DIFF_ADDITION_WASH,
  DIFF_LIGHT_THEME,
  DIFF_LINE_BACKGROUNDS,
  DIFF_LINE_NUMBER,
  buildReadableLightTheme,
  contrastRatio,
  tokenForeground,
} from "../diff-readable-theme";

const BACKGROUNDS = Object.values(DIFF_LINE_BACKGROUNDS);

function clearsDiffLines(hex: string) {
  return BACKGROUNDS.every((background) => contrastRatio(hex, background) >= 4.5);
}

describe("readable diff theme", () => {
  const theme = buildReadableLightTheme();

  it("keeps the registered name and darkens the pale keyword and function colors", () => {
    expect(theme.name).toBe(DIFF_LIGHT_THEME);
    const keyword = tokenForeground(theme, "keyword");
    const fn = tokenForeground(theme, "entity.name.function");
    expect(keyword).toBeTruthy();
    expect(fn).toBeTruthy();
    expect(keyword).not.toBe(tokenForeground(pierreLight, "keyword"));
    expect(fn).not.toBe(tokenForeground(pierreLight, "entity.name.function"));
    expect(clearsDiffLines(keyword!)).toBe(true);
    expect(clearsDiffLines(fn!)).toBe(true);
  });

  it("paints line numbers dark enough to read on the paper and the tinted rows", () => {
    expect(clearsDiffLines(DIFF_LINE_NUMBER)).toBe(true);
    expect(theme.colors["editorLineNumber.foreground"]).toBe(DIFF_LINE_NUMBER);
  });

  it("keeps the addition gutter readable on a wash that separates from the paper", () => {
    expect(contrastRatio(DIFF_ADDITION_WASH, DIFF_LINE_BACKGROUNDS.paper)).toBeGreaterThan(1.3);
    expect(contrastRatio(DIFF_ADDITION_INK, DIFF_ADDITION_WASH)).toBeGreaterThanOrEqual(3);
    expect(theme.colors["gitDecoration.addedResourceForeground"]).toBe(DIFF_ADDITION_INK);
    expect(contrastRatio("#141416", DIFF_ADDITION_WASH)).toBeGreaterThanOrEqual(8);
  });
});
