"use client";

import * as React from "react";
import { Copy, Eye, MoreHorizontal, Sparkles } from "lucide-react";
import { useRouter } from "next/navigation";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

interface Props {
  slug: string;
  onToast: (msg: string) => void;
}

export function RowActions({ slug, onToast }: Props) {
  const router = useRouter();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="ghost"
          size="sm"
          className="size-7 p-0 opacity-0 group-hover:opacity-100 data-[state=open]:opacity-100"
          aria-label="Row actions"
          onClick={(e) => e.stopPropagation()}
          data-testid={`row-actions-${slug}`}
        >
          <MoreHorizontal className="size-3.5" aria-hidden />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="end"
        onClick={(e) => e.stopPropagation()}
        data-testid={`row-actions-menu-${slug}`}
      >
        <DropdownMenuItem
          onSelect={() => router.push(`/design-system/inspector/${slug}`)}
        >
          <Eye className="size-3.5" aria-hidden />
          <span>View in Inspector</span>
        </DropdownMenuItem>
        <DropdownMenuItem
          onSelect={async () => {
            try {
              await navigator.clipboard?.writeText(slug);
              onToast(`Copied slug: ${slug}`);
            } catch {
              onToast("Copy failed — clipboard unavailable.");
            }
          }}
        >
          <Copy className="size-3.5" aria-hidden />
          <span>Copy slug</span>
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem
          onSelect={() => onToast("Prototype gallery coming in v2.")}
        >
          <Sparkles className="size-3.5" aria-hidden />
          <span>View prototypes</span>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
