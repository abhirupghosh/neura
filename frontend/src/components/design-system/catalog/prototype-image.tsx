"use client";

/**
 * Renders the canonical prototype image for a component card. The image is
 * fetched lazily via the existing `usePrototypes` hook — SWR dedupes
 * across cards that share a target, so we don't pay 56× unless the user
 * actually scrolls through the grid.
 *
 * Fallback: a friendly striped placeholder with the component name. We
 * never show a broken image icon.
 */

import { useState } from "react";
import type { DSComponent, Prototype } from "@/lib/design-system/types";
import { usePrototypes } from "@/lib/design-system/hooks";
import { cn } from "@/lib/utils";

interface Props {
  component: DSComponent;
  className?: string;
}

export function PrototypeImage({ component, className }: Props) {
  const { data, isLoading } = usePrototypes(
    component.canonical_prototype_id ? "component" : null,
    component.canonical_prototype_id ? component.id : null,
  );
  const [errored, setErrored] = useState(false);

  const proto = pickCanonical(data, component.canonical_prototype_id);
  const url = proto?.thumbnail_url || proto?.image_url || null;

  if (!component.canonical_prototype_id || !url || errored) {
    return (
      <Placeholder
        name={component.name}
        slug={component.slug}
        loading={isLoading && !!component.canonical_prototype_id}
        className={className}
      />
    );
  }

  // Using a plain <img> rather than next/image: the R2 host is not whitelisted
  // in `next.config` and configuring it is outside this lens's scope.
  return (
    <div
      className={cn(
        "relative flex h-full w-full items-center justify-center overflow-hidden",
        "bg-[repeating-linear-gradient(45deg,var(--muted),var(--muted)_8px,transparent_8px,transparent_16px)]",
        "[background-color:var(--card)]",
        className,
      )}
    >
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src={url}
        alt={component.name}
        loading="lazy"
        decoding="async"
        onError={() => setErrored(true)}
        className="h-full w-full object-contain"
        data-testid="prototype-image"
      />
    </div>
  );
}

function pickCanonical(
  data: Prototype[] | undefined,
  canonicalId: string | null,
): Prototype | null {
  if (!data || data.length === 0) return null;
  if (canonicalId) {
    const found = data.find((p) => p.id === canonicalId);
    if (found) return found;
  }
  return data[0];
}

function Placeholder({
  name,
  slug,
  loading,
  className,
}: {
  name: string;
  slug: string;
  loading: boolean;
  className?: string;
}) {
  return (
    <div
      role="img"
      aria-label={`${name} placeholder`}
      className={cn(
        "relative flex h-full w-full items-center justify-center overflow-hidden",
        "bg-[repeating-linear-gradient(45deg,color-mix(in_oklab,var(--muted)_70%,transparent),color-mix(in_oklab,var(--muted)_70%,transparent)_6px,transparent_6px,transparent_12px)]",
        className,
      )}
      data-testid={loading ? "prototype-loading" : "prototype-placeholder"}
    >
      <div className="rounded-md border bg-background/80 px-3 py-1.5 text-center backdrop-blur-sm">
        <div className="text-xs font-medium text-foreground">{name}</div>
        <div className="text-[10px] font-mono text-muted-foreground">{slug}</div>
      </div>
    </div>
  );
}
