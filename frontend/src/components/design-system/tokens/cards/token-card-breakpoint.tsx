"use client";

import type { Token } from "@/lib/design-system/types";

import { TokenCardScalarUnit } from "./token-card-scalar-unit";

interface Props {
  token: Token;
  onMutate: () => void;
}

export function TokenCardBreakpoint({ token, onMutate }: Props) {
  return (
    <TokenCardScalarUnit
      token={token}
      onMutate={onMutate}
      pair
      renderPreview={(px) => (
        <div className="flex items-end rounded-md border bg-muted/20 p-2 h-12">
          <div
            className="h-full rounded-sm bg-foreground/85"
            style={{ width: `${Math.min(95, (px / 1920) * 100)}%`, minWidth: 8 }}
          />
        </div>
      )}
    />
  );
}
