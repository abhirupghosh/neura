"use client";

/**
 * Per-family editable card registry. `EditableTokenCard` dispatches to
 * the right component for the token's family — and falls back to the
 * generic JSON editor when no specialist exists or when the
 * `value` shape doesn't match the family's expected schema.
 */

import type { Token, TokenFamily } from "@/lib/design-system/types";

import { TokenCardBreakpoint } from "./token-card-breakpoint";
import { TokenCardColor } from "./token-card-color";
import { TokenCardGeneric } from "./token-card-generic";
import { TokenCardIcon } from "./token-card-icon";
import { TokenCardMotion } from "./token-card-motion";
import { TokenCardOpacity } from "./token-card-opacity";
import { TokenCardRadius } from "./token-card-radius";
import { TokenCardShadow } from "./token-card-shadow";
import { TokenCardSpacing } from "./token-card-spacing";
import { TokenCardTypography } from "./token-card-typography";
import { TokenCardZIndex } from "./token-card-z-index";

interface Props {
  token: Token;
  onMutate: () => void;
}

/**
 * Cheap shape-check — does the value look like a JSON object?
 * If `null`, missing, primitive, or array we drop straight to the
 * generic JSON editor so the rest of the form doesn't crash.
 */
function valueIsObject(value: unknown): value is Record<string, unknown> {
  return (
    value !== null &&
    typeof value === "object" &&
    !Array.isArray(value)
  );
}

const REGISTRY: Partial<
  Record<TokenFamily, React.ComponentType<{ token: Token; onMutate: () => void }>>
> = {
  color: TokenCardColor,
  typography: TokenCardTypography,
  spacing: TokenCardSpacing,
  radius: TokenCardRadius,
  shadow: TokenCardShadow,
  motion: TokenCardMotion,
  opacity: TokenCardOpacity,
  z_index: TokenCardZIndex,
  breakpoint: TokenCardBreakpoint,
  icon: TokenCardIcon,
};

export function EditableTokenCard({ token, onMutate }: Props) {
  const Specialist = REGISTRY[token.family];
  if (!Specialist || !valueIsObject(token.value)) {
    return <TokenCardGeneric token={token} onMutate={onMutate} />;
  }
  return <Specialist token={token} onMutate={onMutate} />;
}

export {
  TokenCardBreakpoint,
  TokenCardColor,
  TokenCardGeneric,
  TokenCardIcon,
  TokenCardMotion,
  TokenCardOpacity,
  TokenCardRadius,
  TokenCardShadow,
  TokenCardSpacing,
  TokenCardTypography,
  TokenCardZIndex,
};
