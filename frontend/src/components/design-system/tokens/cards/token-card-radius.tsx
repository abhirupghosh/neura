"use client";

import type { Token } from "@/lib/design-system/types";

import { TokenCardScalarUnit } from "./token-card-scalar-unit";

interface Props {
  token: Token;
  onMutate: () => void;
}

function RadiusPreview({ px }: { px: number }) {
  return (
    <div className="flex items-center justify-center rounded-md border bg-muted/20 p-3">
      <div
        className="size-14 bg-foreground/85 shadow-inner"
        style={{ borderRadius: `${Math.min(px, 9999)}px` }}
      />
    </div>
  );
}

export function TokenCardRadius({ token, onMutate }: Props) {
  return (
    <TokenCardScalarUnit
      token={token}
      onMutate={onMutate}
      PreviewComponent={RadiusPreview}
    />
  );
}
