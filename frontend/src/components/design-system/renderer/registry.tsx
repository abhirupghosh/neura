/**
 * Component registry — maps a design-system component slug to a concrete
 * React render function. The registry is the *only* place that knows how
 * to translate `props_override` JSONB into shadcn primitive props.
 *
 * Coverage (May 2026 prod):
 * - 14 of 30 used slugs map to a local shadcn primitive in `components/ui/`.
 * - The rest fall through to `ComponentPlaceholder` so the section's
 *   structure (slot, position, props_override) stays visible even
 *   without the underlying primitive.
 *
 * When a primitive becomes available locally, add it here — the renderer
 * picks up the change with no other edits.
 */
"use client";

import type { ReactNode } from "react";

import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Separator } from "@/components/ui/separator";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

import { ComponentPlaceholder } from "./placeholder";

export interface RenderContext {
  /** `slot_name` from the `section_components` row, if set. */
  slotName: string | null;
  /** Free-text agent_notes from the junction, if set. */
  agentNotes: string | null;
}

/**
 * A render function for a component slug. Given the merged props
 * (default_props ⊕ props_override) and rendering context, returns the
 * React node to mount.
 */
export type SlugRenderer = (
  props: Record<string, unknown>,
  ctx: RenderContext,
) => ReactNode;

/** Coerce a prop value to string for use as a text child. */
function asText(v: unknown, fallback = ""): string {
  if (v === null || v === undefined) return fallback;
  if (typeof v === "string") return v;
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  return fallback;
}

/** Pull a single prop without trusting its runtime shape. */
function read<T>(props: Record<string, unknown>, key: string): T | undefined {
  return props[key] as T | undefined;
}

// ---------------------------------------------------------------------------
// Per-slug renderers
// ---------------------------------------------------------------------------

const renderButton: SlugRenderer = (props) => {
  const variant = read<string>(props, "variant") ?? "default";
  const size = read<string>(props, "size") ?? "default";
  const children = asText(props.children, "Button");
  const type = (read<string>(props, "type") ?? "button") as
    | "button"
    | "submit"
    | "reset";
  return (
    <Button
      variant={
        variant as
          | "default"
          | "destructive"
          | "outline"
          | "secondary"
          | "ghost"
          | "link"
      }
      size={size as "default" | "xs" | "sm" | "lg" | "icon"}
      type={type}
      disabled={read<boolean>(props, "disabled") ?? false}
    >
      {children}
    </Button>
  );
};

const renderBadge: SlugRenderer = (props) => {
  const variant = (read<string>(props, "variant") ?? "default") as
    | "default"
    | "secondary"
    | "destructive"
    | "outline"
    | "ghost"
    | "link";
  return <Badge variant={variant}>{asText(props.children, "Badge")}</Badge>;
};

const renderInput: SlugRenderer = (props) => (
  <Input
    type={read<string>(props, "type") ?? "text"}
    name={read<string>(props, "name")}
    id={read<string>(props, "id")}
    placeholder={read<string>(props, "placeholder")}
    defaultValue={read<string>(props, "defaultValue")}
    required={read<boolean>(props, "required") ?? false}
    disabled={read<boolean>(props, "disabled") ?? false}
  />
);

const renderTextarea: SlugRenderer = (props) => (
  <Textarea
    name={read<string>(props, "name")}
    id={read<string>(props, "id")}
    placeholder={read<string>(props, "placeholder")}
    defaultValue={read<string>(props, "defaultValue")}
    rows={read<number>(props, "rows") ?? 3}
    disabled={read<boolean>(props, "disabled") ?? false}
  />
);

const renderCheckbox: SlugRenderer = (props) => (
  <div className="flex items-center gap-2">
    <Checkbox
      id={read<string>(props, "id")}
      name={read<string>(props, "name")}
      defaultChecked={read<boolean>(props, "defaultChecked") ?? false}
      disabled={read<boolean>(props, "disabled") ?? false}
    />
    {props.label ? (
      <label htmlFor={read<string>(props, "id")} className="text-sm">
        {asText(props.label)}
      </label>
    ) : null}
  </div>
);

const renderCard: SlugRenderer = (props) => {
  const title = read<string>(props, "title");
  const description = read<string>(props, "description");
  const footerText = read<string>(props, "footerText");
  return (
    <Card>
      {title || description ? (
        <CardHeader>
          {title ? <CardTitle>{title}</CardTitle> : null}
          {description ? (
            <CardDescription>{description}</CardDescription>
          ) : null}
        </CardHeader>
      ) : null}
      {props.children ? (
        <CardContent>{asText(props.children)}</CardContent>
      ) : null}
      {footerText ? <CardFooter>{footerText}</CardFooter> : null}
    </Card>
  );
};

const renderAvatar: SlugRenderer = (props) => {
  const size = (read<string>(props, "size") ?? "default") as
    | "default"
    | "sm"
    | "lg";
  const src = read<string>(props, "src");
  const fallback = asText(props.fallback, "?");
  return (
    <Avatar size={size}>
      {src ? <AvatarImage src={src} alt={asText(props.alt, "avatar")} /> : null}
      <AvatarFallback>{fallback}</AvatarFallback>
    </Avatar>
  );
};

const renderSeparator: SlugRenderer = (props) => {
  const orientation = (read<string>(props, "orientation") ??
    "horizontal") as "horizontal" | "vertical";
  return <Separator orientation={orientation} />;
};

const renderScrollArea: SlugRenderer = (_props, ctx) => (
  <ScrollArea className="h-32 rounded-md border p-2 text-xs text-muted-foreground">
    scroll-area · slot {ctx.slotName ?? "—"}
  </ScrollArea>
);

const renderTabs: SlugRenderer = (props) => {
  const items =
    (read<Array<{ value: string; label: string }>>(props, "items") ?? [
      { value: "one", label: "Tab one" },
      { value: "two", label: "Tab two" },
    ]);
  const defaultValue = items[0]?.value ?? "one";
  return (
    <Tabs defaultValue={defaultValue}>
      <TabsList>
        {items.map((item) => (
          <TabsTrigger key={item.value} value={item.value}>
            {item.label}
          </TabsTrigger>
        ))}
      </TabsList>
      {items.map((item) => (
        <TabsContent key={item.value} value={item.value}>
          <div className="text-xs text-muted-foreground">
            tab content placeholder — {item.label}
          </div>
        </TabsContent>
      ))}
    </Tabs>
  );
};

const renderTable: SlugRenderer = (props) => {
  const headers =
    read<string[]>(props, "headers") ?? ["Column A", "Column B", "Column C"];
  return (
    <Table>
      <TableHeader>
        <TableRow>
          {headers.map((h) => (
            <TableHead key={h}>{h}</TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        <TableRow>
          {headers.map((h) => (
            <TableCell key={h} className="text-muted-foreground">
              —
            </TableCell>
          ))}
        </TableRow>
      </TableBody>
    </Table>
  );
};

const renderLabel: SlugRenderer = (props) => (
  <label
    htmlFor={read<string>(props, "htmlFor")}
    className="text-sm font-medium leading-none"
  >
    {asText(props.children, "Label")}
  </label>
);

const renderForm: SlugRenderer = (_props, ctx) => (
  <div
    className={cn(
      "rounded-md border border-dashed border-blue-500/40 bg-blue-500/5",
      "px-3 py-2 text-[11px] uppercase tracking-wider text-blue-700",
      "dark:text-blue-400",
    )}
  >
    form context · slot {ctx.slotName ?? "root"}
  </div>
);

const renderAspectRatio: SlugRenderer = (props) => {
  const ratio = read<number>(props, "ratio") ?? 16 / 9;
  return (
    <div
      style={{ aspectRatio: String(ratio) }}
      className="w-full rounded-md bg-muted text-center text-[10px] uppercase text-muted-foreground"
    >
      <span className="block py-2">media slot · ratio {ratio}</span>
    </div>
  );
};

const renderAlert: SlugRenderer = (props) => {
  const variant = read<string>(props, "variant") ?? "info";
  return (
    <div
      className={cn(
        "rounded-md border px-3 py-2 text-xs",
        variant === "info"
          ? "border-blue-500/40 bg-blue-500/5 text-blue-700 dark:text-blue-400"
          : variant === "success"
            ? "border-emerald-500/40 bg-emerald-500/5 text-emerald-700"
            : variant === "warning"
              ? "border-amber-500/40 bg-amber-500/5 text-amber-700"
              : "border-destructive/40 bg-destructive/5 text-destructive",
      )}
    >
      {asText(props.children, `alert · ${variant}`)}
    </div>
  );
};

const renderProgress: SlugRenderer = (props) => {
  const value = read<number>(props, "value") ?? 50;
  const clamped = Math.max(0, Math.min(100, value));
  return (
    <div className="h-2 w-full overflow-hidden rounded-full bg-muted">
      <div
        className="h-full bg-primary transition-all"
        style={{ width: `${clamped}%` }}
      />
    </div>
  );
};

const renderSpinner: SlugRenderer = () => (
  <div
    role="status"
    aria-label="loading"
    className="h-4 w-4 animate-spin rounded-full border-2 border-muted border-t-primary"
  />
);

const renderButtonGroup: SlugRenderer = (props) => {
  const items =
    read<Array<{ value: string; label: string }>>(props, "items") ?? [];
  const orientation = (read<string>(props, "orientation") ??
    "horizontal") as "horizontal" | "vertical";
  if (items.length === 0) {
    return (
      <div className="inline-flex gap-1 rounded-md border bg-card p-1 text-xs text-muted-foreground">
        button-group · (no items)
      </div>
    );
  }
  return (
    <div
      role="group"
      className={cn(
        "inline-flex rounded-md border bg-card p-1",
        orientation === "vertical" ? "flex-col" : "flex-row",
      )}
    >
      {items.map((item) => (
        <Button key={item.value} variant="ghost" size="sm">
          {item.label}
        </Button>
      ))}
    </div>
  );
};

// ---------------------------------------------------------------------------
// Registry table
// ---------------------------------------------------------------------------

const REGISTRY: Record<string, SlugRenderer> = {
  button: renderButton,
  badge: renderBadge,
  input: renderInput,
  textarea: renderTextarea,
  checkbox: renderCheckbox,
  card: renderCard,
  avatar: renderAvatar,
  separator: renderSeparator,
  "scroll-area": renderScrollArea,
  tabs: renderTabs,
  table: renderTable,
  // Inline / synthesized renderers for slugs without a local primitive:
  label: renderLabel,
  form: renderForm,
  "aspect-ratio": renderAspectRatio,
  alert: renderAlert,
  progress: renderProgress,
  spinner: renderSpinner,
  "button-group": renderButtonGroup,
};

/** Returns true iff the slug has a dedicated renderer (not a placeholder). */
export function isRegistered(slug: string): boolean {
  return slug in REGISTRY;
}

/** All slugs with a dedicated renderer — useful for tests / surface audits. */
export function registeredSlugs(): string[] {
  return Object.keys(REGISTRY).sort();
}

/**
 * Look up a slug and render. Unknown slugs fall through to a labeled
 * placeholder so the section's structure is still visible.
 */
export function renderComponent(
  slug: string,
  mergedProps: Record<string, unknown>,
  ctx: RenderContext,
): ReactNode {
  const fn = REGISTRY[slug];
  if (fn) return fn(mergedProps, ctx);
  return (
    <ComponentPlaceholder
      slug={slug}
      slotName={ctx.slotName}
      mergedProps={mergedProps}
    />
  );
}
