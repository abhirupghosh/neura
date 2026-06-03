"use client";

import type { Token } from "@/lib/design-system/types";

import { TokenCardScalarUnit } from "./token-card-scalar-unit";

interface Props {
  token: Token;
  onMutate: () => void;
}

function SpacingPreview({ px }: { px: number }) {
  return (
    <div className="flex items-center rounded-md border bg-muted/30 px-3 py-2">
      <div
        className="h-3 rounded-sm bg-foreground"
        style={{ width: `${Math.min(95, (px / 64) * 100)}%`, minWidth: 4 }}
      />
    </div>
  );
}

export function TokenCardSpacing({ token, onMutate }: Props) {
  return (
    <TokenCardScalarUnit
      token={token}
      onMutate={onMutate}
      PreviewComponent={SpacingPreview}
    />
  );
}
