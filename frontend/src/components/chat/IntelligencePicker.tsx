"use client";

import { useState } from "react";
import {
  ArrowLeft,
  Check,
  ChevronDown,
  ChevronRight,
  Gauge,
  Rocket,
  Sparkles,
  Telescope,
  type LucideIcon,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Drawer,
  DrawerContent,
  DrawerDescription,
  DrawerHeader,
  DrawerTitle,
  DrawerTrigger,
} from "@/components/ui/drawer";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { useIsMobile } from "@/hooks/use-is-mobile";
import { cn } from "@/lib/utils";

type ModelFamily = "anthropic" | "openai" | "deepseek" | "zai";

type ModelEntry = {
  id: string;
  label: string;
  fullLabel: string;
  description: string;
  family: ModelFamily;
};

const MODELS: ModelEntry[] = [
  {
    id: "anthropic/claude-sonnet-4.6",
    label: "Sonnet",
    fullLabel: "Claude Sonnet 4.6",
    description: "Balanced reasoning and speed. The everyday default.",
    family: "anthropic",
  },
  {
    id: "openai/gpt-oss-120b:nitro",
    label: "GPT-OSS 120B",
    fullLabel: "GPT-OSS 120B",
    description: "Open-weight OpenAI model on Groq. Fast, graded reasoning.",
    family: "openai",
  },
  {
    id: "z-ai/glm-4.7:nitro",
    label: "GLM 4.7",
    fullLabel: "Z.ai GLM 4.7",
    description: "Strong open model on Vertex. Reasons thoroughly by default.",
    family: "zai",
  },
  {
    id: "openai/gpt-5.5",
    label: "GPT-5.5",
    fullLabel: "GPT-5.5",
    description: "Frontier OpenAI model. Best for hard problems.",
    family: "openai",
  },
  {
    id: "openai/gpt-5.4",
    label: "GPT-5.4",
    fullLabel: "GPT-5.4",
    description: "Reliable previous generation. Faster than 5.5.",
    family: "openai",
  },
  {
    id: "openai/gpt-5.4-mini",
    label: "GPT-5.4 Mini",
    fullLabel: "GPT-5.4 Mini",
    description: "Light and quick. Good for short replies and chat.",
    family: "openai",
  },
  {
    id: "deepseek/deepseek-v4-pro",
    label: "DeepSeek V4 Pro",
    fullLabel: "DeepSeek V4 Pro",
    description: "DeepSeek's frontier model. Default for Slack.",
    family: "deepseek",
  },
];

type EffortEntry = {
  id: ReasoningEffort;
  label: string;
  description: string;
  icon: LucideIcon;
};

const EFFORTS: readonly EffortEntry[] = [
  {
    id: "low",
    label: "Instant",
    description: "Quick replies for everyday questions.",
    icon: Rocket,
  },
  {
    id: "medium",
    label: "Standard",
    description: "Default thinking depth. Good for most work.",
    icon: Sparkles,
  },
  {
    id: "high",
    label: "Heavy",
    description: "More effort for harder problems. Slower.",
    icon: Telescope,
  },
] as const;

export type ReasoningEffort = "low" | "medium" | "high";

const FAMILY_DOT: Record<ModelFamily, string> = {
  anthropic: "bg-orange-500",
  openai: "bg-emerald-500",
  deepseek: "bg-sky-500",
  zai: "bg-violet-500",
};

function findModel(id: string): ModelEntry {
  return MODELS.find((entry) => entry.id === id) || MODELS[0];
}

function findEffort(id: ReasoningEffort): EffortEntry {
  return EFFORTS.find((entry) => entry.id === id) || EFFORTS[1];
}

export function IntelligencePicker({
  model,
  reasoningEffort,
  onModelChange,
  onReasoningEffortChange,
}: {
  model: string;
  reasoningEffort: ReasoningEffort;
  onModelChange: (model: string) => void;
  onReasoningEffortChange: (effort: ReasoningEffort) => void;
}) {
  const [open, setOpen] = useState(false);
  const [view, setView] = useState<"compact" | "full">("compact");
  const isMobile = useIsMobile();
  const activeModel = model ? findModel(model) : null;
  const activeEffort = findEffort(reasoningEffort);

  function handleOpenChange(next: boolean) {
    setOpen(next);
    if (!next) {
      setView("compact");
    }
  }

  const trigger = (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      className="h-8 min-w-0 shrink gap-1.5 truncate rounded-full px-2.5 text-xs font-medium text-foreground hover:bg-accent"
      aria-label="Model and reasoning"
    >
      <span
        className={cn(
          "h-1.5 w-1.5 shrink-0 rounded-full",
          activeModel ? FAMILY_DOT[activeModel.family] : "bg-muted-foreground/40"
        )}
        aria-hidden
      />
      <span className="truncate">{activeModel?.label || "Model"}</span>
      <span className="hidden text-muted-foreground sm:inline" aria-hidden>
        ·
      </span>
      <span className="hidden truncate text-muted-foreground sm:inline">
        {activeEffort.label}
      </span>
      <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
    </Button>
  );

  const body =
    view === "compact" ? (
      <CompactView
        activeModelId={model}
        activeEffort={activeEffort}
        onPickModel={(id) => {
          onModelChange(id);
          setOpen(false);
        }}
        onConfigure={() => setView("full")}
      />
    ) : (
      <FullView
        activeModelId={model}
        activeEffort={reasoningEffort}
        onModelChange={onModelChange}
        onEffortChange={onReasoningEffortChange}
        onBack={() => setView("compact")}
      />
    );

  if (isMobile) {
    return (
      <Drawer open={open} onOpenChange={handleOpenChange}>
        <DrawerTrigger asChild>{trigger}</DrawerTrigger>
        <DrawerContent
          data-testid="intelligence-picker-drawer"
          className="px-0 pb-2"
        >
          <DrawerHeader className="sr-only">
            <DrawerTitle>Intelligence</DrawerTitle>
            <DrawerDescription>Pick a model and reasoning effort.</DrawerDescription>
          </DrawerHeader>
          <div className="max-h-[80dvh] overflow-y-auto">{body}</div>
        </DrawerContent>
      </Drawer>
    );
  }

  return (
    <Popover open={open} onOpenChange={handleOpenChange}>
      <PopoverTrigger asChild>{trigger}</PopoverTrigger>
      <PopoverContent
        data-testid="intelligence-picker-popover"
        className="w-80 p-0"
        align="start"
        sideOffset={6}
      >
        {body}
      </PopoverContent>
    </Popover>
  );
}

function CompactView({
  activeModelId,
  activeEffort,
  onPickModel,
  onConfigure,
}: {
  activeModelId: string;
  activeEffort: EffortEntry;
  onPickModel: (id: string) => void;
  onConfigure: () => void;
}) {
  return (
    <div className="flex flex-col">
      <div className="px-3 pb-2 pt-3">
        <div className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
          Model
        </div>
      </div>
      <div className="flex flex-col px-1.5 pb-1.5">
        {MODELS.map((entry) => {
          const isActive = entry.id === activeModelId;
          return (
            <button
              key={entry.id}
              type="button"
              aria-pressed={isActive}
              onClick={() => onPickModel(entry.id)}
              className={cn(
                "group flex items-center gap-2.5 rounded-md px-2 py-2 text-left transition-colors",
                "hover:bg-accent",
                isActive && "bg-accent/60"
              )}
            >
              <span
                className={cn("h-1.5 w-1.5 shrink-0 rounded-full", FAMILY_DOT[entry.family])}
                aria-hidden
              />
              <span className="flex flex-1 items-baseline gap-1.5 truncate">
                <span className="text-sm font-medium text-foreground">{entry.fullLabel}</span>
                {isActive && (
                  <span className="text-xs text-muted-foreground">· {activeEffort.label}</span>
                )}
              </span>
              {isActive && <Check className="h-3.5 w-3.5 shrink-0 text-foreground" />}
            </button>
          );
        })}
      </div>
      <div className="border-t" />
      <button
        type="button"
        onClick={onConfigure}
        className="flex items-center justify-between gap-2 px-4 py-2.5 text-sm text-foreground transition-colors hover:bg-accent"
      >
        <span className="flex items-center gap-2">
          <Gauge className="h-3.5 w-3.5 text-muted-foreground" />
          Configure intelligence
        </span>
        <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" />
      </button>
    </div>
  );
}

function FullView({
  activeModelId,
  activeEffort,
  onModelChange,
  onEffortChange,
  onBack,
}: {
  activeModelId: string;
  activeEffort: ReasoningEffort;
  onModelChange: (model: string) => void;
  onEffortChange: (effort: ReasoningEffort) => void;
  onBack: () => void;
}) {
  return (
    <div className="flex flex-col">
      <div className="flex items-center gap-2 border-b px-3 py-2.5">
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className="h-7 w-7 -ml-1"
          onClick={onBack}
          aria-label="Back"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
        </Button>
        <div className="text-sm font-semibold text-foreground">Intelligence</div>
      </div>

      <div className="px-3 pb-1 pt-3">
        <div className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
          Model
        </div>
      </div>
      <div className="flex flex-col gap-1 px-1.5 pb-2">
        {MODELS.map((entry) => {
          const isActive = entry.id === activeModelId;
          return (
            <button
              key={entry.id}
              type="button"
              onClick={() => onModelChange(entry.id)}
              className={cn(
                "flex items-start gap-2.5 rounded-md border border-transparent px-2 py-2 text-left transition-colors",
                "hover:bg-accent",
                isActive && "border-border bg-accent/60"
              )}
              aria-pressed={isActive}
            >
              <span
                className={cn(
                  "mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full",
                  FAMILY_DOT[entry.family]
                )}
                aria-hidden
              />
              <span className="flex-1">
                <span className="flex items-center justify-between gap-2">
                  <span className="text-sm font-medium text-foreground">{entry.fullLabel}</span>
                  {isActive && <Check className="h-3.5 w-3.5 text-foreground" />}
                </span>
                <span className="mt-0.5 block text-xs leading-snug text-muted-foreground">
                  {entry.description}
                </span>
              </span>
            </button>
          );
        })}
      </div>

      <div className="border-t px-3 pb-1 pt-3">
        <div className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
          Reasoning effort
        </div>
      </div>
      <div className="flex flex-col gap-1 px-1.5 pb-2">
        {EFFORTS.map((entry) => {
          const isActive = entry.id === activeEffort;
          const Icon = entry.icon;
          return (
            <button
              key={entry.id}
              type="button"
              onClick={() => onEffortChange(entry.id)}
              className={cn(
                "flex items-start gap-2.5 rounded-md border border-transparent px-2 py-2 text-left transition-colors",
                "hover:bg-accent",
                isActive && "border-border bg-accent/60"
              )}
              aria-pressed={isActive}
            >
              <span
                className={cn(
                  "mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-md",
                  isActive ? "bg-foreground text-background" : "bg-muted text-muted-foreground"
                )}
                aria-hidden
              >
                <Icon className="h-3 w-3" />
              </span>
              <span className="flex-1">
                <span className="flex items-center justify-between gap-2">
                  <span className="text-sm font-medium text-foreground">{entry.label}</span>
                  {isActive && <Check className="h-3.5 w-3.5 text-foreground" />}
                </span>
                <span className="mt-0.5 block text-xs leading-snug text-muted-foreground">
                  {entry.description}
                </span>
              </span>
            </button>
          );
        })}
      </div>
      <div className="border-t px-3 py-2 text-[11px] leading-snug text-muted-foreground">
        Heavier effort gives more thorough answers, but replies take longer.
      </div>
    </div>
  );
}
