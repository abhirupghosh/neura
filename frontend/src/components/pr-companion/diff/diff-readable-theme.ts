import pierreLight from "@pierre/theme/pierre-light";
import { registerCustomTheme } from "@pierre/diffs";
import type { ThemeRegistration } from "shiki";

/** Registered light theme. Dark stays on Pierre's own dark theme. */
export const DIFF_LIGHT_THEME = "neura-diff-light";

/** Line numbers use the same ink as the code, so they do not read as a pale gray column. */
export const DIFF_LINE_NUMBER = "#141416";

/**
 * Addition gutter ink. Pierre's `#00cab1` is 1.9:1 on the addition row.
 * This step stays the same hue and clears 3:1 on the addition wash.
 */
export const DIFF_ADDITION_INK = "#026e56";

/**
 * Addition row wash. Pierre mixes 12% of the teal into the paper, which is
 * 1.1:1 against a context line. This wash is the row the gutter sits on.
 */
export const DIFF_ADDITION_WASH = "#b9dacb";

export const DIFF_LINE_NUMBER_OVERRIDE_CSS = `
:host {
  --diffs-fg-number-override: ${DIFF_LINE_NUMBER};
  --diffs-addition-color-override: light-dark(${DIFF_ADDITION_INK}, var(--diffs-added-dark));
  --diffs-bg-addition-override: light-dark(${DIFF_ADDITION_WASH}, #14382c);
}
[data-column-number] {
  color: ${DIFF_LINE_NUMBER} !important;
}
`;

const MIN_CONTRAST = 8;
const INK = "#141416";

/** Backgrounds the light diff actually paints: white, the deletion tint, and the addition wash. */
export const DIFF_LINE_BACKGROUNDS = {
  paper: "#ffffff",
  deletion: mixHex("#ffffff", "#ff2e3f", 0.2),
  addition: DIFF_ADDITION_WASH,
} as const;

type TokenColor = {
  readonly name?: string;
  readonly scope?: string | string[];
  readonly settings: Readonly<Record<string, string>>;
};

/** Pierre ships a frozen theme. Callers only need to read token colors. */
type PierreTheme = {
  readonly name?: string;
  readonly type?: string;
  readonly colors?: Readonly<Record<string, string>>;
  readonly tokenColors: readonly TokenColor[];
  readonly semanticTokenColors?: Readonly<
    Record<string, string | Readonly<Record<string, string>>>
  >;
};

type MutableTheme = {
  name: string;
  type: "light" | "dark";
  colors: Record<string, string>;
  tokenColors: Array<TokenColor & { settings: Record<string, string> }>;
  semanticTokenColors?: Record<string, string | Record<string, string>>;
};

function channel(hex: string, index: number): number {
  return Number.parseInt(hex.slice(1 + index * 2, 3 + index * 2), 16);
}

function mixHex(base: string, ink: string, inkAmount: number): string {
  const parts = [0, 1, 2].map((index) => {
    const value = Math.round(channel(base, index) * (1 - inkAmount) + channel(ink, index) * inkAmount);
    return value.toString(16).padStart(2, "0");
  });
  return `#${parts.join("")}`;
}

function linear(channelByte: number): number {
  const value = channelByte / 255;
  return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
}

function luminance(hex: string): number {
  return (
    0.2126 * linear(channel(hex, 0)) +
    0.7152 * linear(channel(hex, 1)) +
    0.0722 * linear(channel(hex, 2))
  );
}

export function contrastRatio(foreground: string, background: string): number {
  const lighter = Math.max(luminance(foreground), luminance(background));
  const darker = Math.min(luminance(foreground), luminance(background));
  return (lighter + 0.05) / (darker + 0.05);
}

function worstContrast(hex: string): number {
  return Math.min(
    contrastRatio(hex, DIFF_LINE_BACKGROUNDS.paper),
    contrastRatio(hex, DIFF_LINE_BACKGROUNDS.deletion),
    contrastRatio(hex, DIFF_LINE_BACKGROUNDS.addition),
  );
}

/** Keep the hue. Add ink until the color clears the diff-line backgrounds. */
export function darkenForDiffLine(hex: string): string {
  if (!/^#[0-9a-fA-F]{6}$/.test(hex)) return hex;
  if (worstContrast(hex) >= MIN_CONTRAST) return hex;
  let low = 0;
  let high = 1;
  let best = INK;
  for (let step = 0; step < 20; step += 1) {
    const mid = (low + high) / 2;
    const next = mixHex(hex, INK, mid);
    if (worstContrast(next) >= MIN_CONTRAST) {
      best = next;
      high = mid;
    } else {
      low = mid;
    }
  }
  return best;
}

function darkenSettings(settings: Record<string, string>): Record<string, string> {
  const next = { ...settings };
  if (typeof next.foreground === "string") next.foreground = darkenForDiffLine(next.foreground);
  return next;
}

export function buildReadableLightTheme(): MutableTheme {
  const source = JSON.parse(JSON.stringify(pierreLight)) as MutableTheme;
  source.name = DIFF_LIGHT_THEME;
  source.colors["editorLineNumber.foreground"] = DIFF_LINE_NUMBER;
  source.colors["editorLineNumber.activeForeground"] = DIFF_LINE_NUMBER;
  source.colors["gitDecoration.addedResourceForeground"] = DIFF_ADDITION_INK;
  source.colors["gitDecoration.untrackedResourceForeground"] = DIFF_ADDITION_INK;
  source.tokenColors = source.tokenColors.map((token) => ({
    ...token,
    settings: darkenSettings(token.settings),
  }));
  if (source.semanticTokenColors) {
    source.semanticTokenColors = Object.fromEntries(
      Object.entries(source.semanticTokenColors).map(([key, value]) => {
        if (typeof value === "string") return [key, darkenForDiffLine(value)];
        return [key, darkenSettings(value)];
      }),
    );
  }
  return source;
}

export function tokenForeground(theme: PierreTheme, scope: string): string | undefined {
  for (const token of theme.tokenColors) {
    const scopes = Array.isArray(token.scope) ? token.scope : token.scope ? [token.scope] : [];
    if (scopes.includes(scope) && token.settings.foreground) return token.settings.foreground;
  }
  return undefined;
}

let registered = false;

export function ensureReadableDiffTheme(): void {
  if (registered) return;
  registered = true;
  registerCustomTheme(DIFF_LIGHT_THEME, () =>
    // Shiki types semantic colors as flat strings. This theme nests them.
    Promise.resolve(buildReadableLightTheme() as ThemeRegistration),
  );
}
