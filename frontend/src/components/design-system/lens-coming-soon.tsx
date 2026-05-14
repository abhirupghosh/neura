"use client";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Sparkles } from "lucide-react";

interface LensComingSoonProps {
  lens: string;
  description: string;
  /**
   * Optional bullet list of capabilities the lens will deliver once the
   * dedicated subagent ships it. Rendered as muted-tone hints so the
   * screenshots are informative instead of placeholder-empty.
   */
  capabilities?: string[];
}

/**
 * Placeholder card rendered by every lens stub. The wording is intentional:
 * each lens entry in the rail navigates the designer to *something*
 * meaningful even before its subagent has shipped, so the seven-fan-out
 * delivery feels coherent rather than half-built.
 */
export function LensComingSoon({
  lens,
  description,
  capabilities,
}: LensComingSoonProps) {
  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-baseline gap-3">
        <h1 className="text-2xl font-semibold tracking-tight">{lens}</h1>
        <Badge variant="secondary" className="text-xs">
          <Sparkles className="mr-1 h-3 w-3" />
          coming soon
        </Badge>
      </div>

      <Card className="max-w-3xl">
        <CardHeader>
          <CardTitle className="text-base font-medium">
            What this lens will do
          </CardTitle>
          <CardDescription>{description}</CardDescription>
        </CardHeader>
        {capabilities && capabilities.length > 0 ? (
          <CardContent>
            <ul className="space-y-2 text-sm text-muted-foreground">
              {capabilities.map((cap) => (
                <li key={cap} className="flex gap-2">
                  <span aria-hidden className="select-none text-primary/60">
                    ›
                  </span>
                  <span>{cap}</span>
                </li>
              ))}
            </ul>
          </CardContent>
        ) : null}
      </Card>

      <p className="max-w-2xl text-xs text-muted-foreground">
        The foundation contract is in place. A dedicated lens subagent is
        building this view against{" "}
        <code className="font-mono">/api/design-system/*</code> and the
        SWR hooks in <code className="font-mono">frontend/src/lib/design-system/</code>.
      </p>
    </div>
  );
}
