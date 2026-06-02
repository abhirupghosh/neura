"use client";

/**
 * Renders the canonical prototype image for a component card. The image is
 * fetched lazily via the existing `usePrototypes` hook. Cards are all mounted
 * in the catalog grid, so we only enable the request once a card is near the
 * viewport or the user interacts with it.
 *
 * Fallback: a friendly striped placeholder with the component name. We
 * never show a broken image icon.
 */

import { useEffect, useRef, useState } from "react";
import Image from "next/image";
import type { DSComponent, Prototype } from "@/lib/design-system/types";
import { usePrototypes } from "@/lib/design-system/hooks";
import {
  isAbsoluteAssetUrl,
  passthroughAssetImageLoader,
  rewriteAssetUrl,
} from "@/lib/design-system/asset-url";
import { cn } from "@/lib/utils";

interface Props {
  component: DSComponent;
  className?: string;
}

export function PrototypeImage({ component, className }: Props) {
  const hasCanonical = !!component.canonical_prototype_id;
  const [shouldFetch, setShouldFetch] = useState(
    () => typeof IntersectionObserver === "undefined",
  );
  const rootRef = useRef<HTMLDivElement | null>(null);
  const { data, isLoading } = usePrototypes(
    hasCanonical && shouldFetch ? "component" : null,
    hasCanonical && shouldFetch ? component.id : null,
  );
  const [errored, setErrored] = useState(false);

  useEffect(() => {
    if (!hasCanonical || shouldFetch) return;
    const node = rootRef.current;
    if (!node) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setShouldFetch(true);
          observer.disconnect();
        }
      },
      { rootMargin: "240px 0px" },
    );
    // react-doctor-disable-next-line react-doctor/no-adjust-state-on-prop-change -- IntersectionObserver subscription, not prop-derived state.
    observer.observe(node);
    return () => observer.disconnect();
  }, [hasCanonical, shouldFetch]);

  const loadNow = () => {
    if (hasCanonical) setShouldFetch(true);
  };

  const proto = pickCanonical(data, component.canonical_prototype_id);
  const url = rewriteAssetUrl(proto?.thumbnail_url || proto?.image_url || null);
  const isAbsoluteImage = isAbsoluteAssetUrl(url);

  if (!component.canonical_prototype_id || !url || errored) {
    return (
      <div
        ref={rootRef}
        onMouseEnter={loadNow}
        onFocus={loadNow}
        className="h-full w-full"
      >
        <Placeholder
          name={component.name}
          slug={component.slug}
          loading={isLoading && hasCanonical}
          className={className}
        />
      </div>
    );
  }

  return (
    <div
      ref={rootRef}
      onMouseEnter={loadNow}
      onFocus={loadNow}
      className={cn(
        "relative flex h-full w-full items-center justify-center overflow-hidden",
        "bg-[repeating-linear-gradient(45deg,var(--muted),var(--muted)_8px,transparent_8px,transparent_16px)]",
        "[background-color:var(--card)]",
        className,
      )}
    >
      <Image
        src={url}
        alt={component.name}
        fill
        sizes="(max-width: 768px) 50vw, 240px"
        loader={isAbsoluteImage ? passthroughAssetImageLoader : undefined}
        unoptimized={isAbsoluteImage}
        loading="lazy"
        decoding="async"
        onError={() => setErrored(true)}
        className="object-contain"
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
    <figure
      aria-label={`${name} placeholder`}
      className={cn(
        "relative m-0 flex h-full w-full items-center justify-center overflow-hidden",
        "bg-[repeating-linear-gradient(45deg,color-mix(in_oklab,var(--muted)_70%,transparent),color-mix(in_oklab,var(--muted)_70%,transparent)_6px,transparent_6px,transparent_12px)]",
        className,
      )}
      data-testid={loading ? "prototype-loading" : "prototype-placeholder"}
    >
      <div className="rounded-md border bg-background/80 px-3 py-1.5 text-center backdrop-blur-sm">
        <div className="text-xs font-medium text-foreground">{name}</div>
        <div className="text-[10px] font-mono text-muted-foreground">{slug}</div>
      </div>
    </figure>
  );
}
