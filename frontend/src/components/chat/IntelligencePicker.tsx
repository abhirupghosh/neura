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

type ModelProvider =
  | "openai"
  | "google"
  | "anthropic"
  | "deepseek"
  | "alibaba"
  | "meta"
  | "moonshot"
  | "zai"
  | "mistral"
  | "oss";

type ModelEntry = {
  id: string;
  label: string;
  fullLabel: string;
  description: string;
  provider: ModelProvider;
  /** Picker efforts this gateway model accepts. Empty means omit reasoning_effort. */
  efforts: readonly ReasoningEffort[];
};

const PROVIDER_LABEL: Record<ModelProvider, string> = {
  openai: "OpenAI",
  google: "Google",
  anthropic: "Anthropic",
  deepseek: "DeepSeek",
  alibaba: "Alibaba",
  meta: "Meta",
  moonshot: "Moonshot",
  zai: "Z.ai",
  mistral: "Mistral",
  oss: "Open weights",
};

const PROVIDER_DOT: Record<ModelProvider, string> = {
  openai: "bg-primary",
  google: "bg-foreground",
  anthropic: "bg-brand-accent",
  deepseek: "bg-chart-1",
  alibaba: "bg-chart-2",
  meta: "bg-chart-3",
  moonshot: "bg-chart-4",
  zai: "bg-chart-5",
  mistral: "bg-muted-foreground",
  oss: "bg-foreground/70",
};

const DEFAULT_MODEL_ID = "openai/gpt-6.1-sol";
const ALL_EFFORTS = ["low", "medium", "high"] as const satisfies readonly ReasoningEffort[];

// Must match the backend catalog in src/neura/llm/models.py (CHAT_MODELS):
// the chat API rejects any other model id with a 422. Ids and capabilities are
// the Vercel AI Gateway catalog (GET /v1/models, 2026-11-16). No Fable models.
export const MODELS: readonly ModelEntry[] = [
  {
    id: "openai/gpt-6-astra",
    label: "Astra",
    fullLabel: "GPT-6 Astra",
    description: "1.05M context. Tools, vision, and reasoning.",
    provider: "openai",
    efforts: ALL_EFFORTS,
  },
  {
    id: "openai/gpt-6.1-sol",
    label: "Sol",
    fullLabel: "GPT-6.1 Sol",
    description: "1.05M context. Tools, vision, and reasoning. Default for chat.",
    provider: "openai",
    efforts: ALL_EFFORTS,
  },
  {
    id: "openai/gpt-6.1-terra",
    label: "Terra",
    fullLabel: "GPT-6.1 Terra",
    description: "1.05M context. Tools, vision, and reasoning.",
    provider: "openai",
    efforts: ALL_EFFORTS,
  },
  {
    id: "openai/gpt-6-luna",
    label: "Luna",
    fullLabel: "GPT-6 Luna",
    description: "1.05M context. Fast and inexpensive. Tools, vision, and reasoning.",
    provider: "openai",
    efforts: ALL_EFFORTS,
  },
  {
    id: "google/gemini-4-hydrogen",
    label: "Hydrogen",
    fullLabel: "Gemini 4 Hydrogen",
    description: "1M context. Tools, vision, and reasoning.",
    provider: "google",
    efforts: ALL_EFFORTS,
  },
  {
    id: "google/gemini-4-argon",
    label: "Argon",
    fullLabel: "Gemini 4 Argon",
    description: "1M context. Tools, vision, and reasoning.",
    provider: "google",
    efforts: ALL_EFFORTS,
  },
  {
    id: "google/gemini-4-carbon",
    label: "Carbon",
    fullLabel: "Gemini 4 Carbon",
    description: "1M context. Tools, vision, and reasoning.",
    provider: "google",
    efforts: ALL_EFFORTS,
  },
  {
    id: "anthropic/claude-sonnet-5.5",
    label: "Sonnet",
    fullLabel: "Claude Sonnet 5.5",
    description: "1M context. Tools, vision, and reasoning.",
    provider: "anthropic",
    efforts: ALL_EFFORTS,
  },
  {
    id: "anthropic/claude-opus-5.5",
    label: "Opus",
    fullLabel: "Claude Opus 5.5",
    description: "1M context. Tools, vision, and reasoning.",
    provider: "anthropic",
    efforts: ALL_EFFORTS,
  },
  {
    id: "anthropic/claude-haiku-5.5",
    label: "Haiku",
    fullLabel: "Claude Haiku 5.5",
    description: "1M context. Fast. Tools, vision, and reasoning.",
    provider: "anthropic",
    efforts: ALL_EFFORTS,
  },
  {
    id: "deepseek/deepseek-v4.1-flash",
    label: "DeepSeek",
    fullLabel: "DeepSeek V4.1 Flash",
    description: "1M context. Tools, vision, and reasoning. Low or high effort.",
    provider: "deepseek",
    efforts: ["low", "high"],
  },
  {
    id: "alibaba/qwen4-max",
    label: "Qwen",
    fullLabel: "Qwen 4 Max",
    description: "1M context. Tools, vision, and reasoning. Low or high effort.",
    provider: "alibaba",
    efforts: ["low", "high"],
  },
  {
    id: "meta/llama-4-maverick",
    label: "Llama",
    fullLabel: "Llama 4 Maverick",
    description: "128K context. Tools and vision. No reasoning-effort control.",
    provider: "meta",
    efforts: [],
  },
  {
    id: "moonshotai/kimi-k3.1-pro",
    label: "Kimi",
    fullLabel: "Kimi K3.1 Pro",
    description: "1M context. Tools, vision, and reasoning. Low or high effort.",
    provider: "moonshot",
    efforts: ["low", "high"],
  },
  {
    id: "zai/glm-5.3",
    label: "GLM",
    fullLabel: "GLM 5.3",
    description: "1M context. Tools and reasoning. Low or high effort.",
    provider: "zai",
    efforts: ["low", "high"],
  },
  {
    id: "mistral/mistral-large-4",
    label: "Mistral",
    fullLabel: "Mistral Large 4",
    description: "1M context. Tools, vision, and reasoning. High effort only.",
    provider: "mistral",
    efforts: ["high"],
  },
  {
    id: "openai/gpt-oss-120b",
    label: "GPT-OSS",
    fullLabel: "GPT OSS 120B",
    description: "131K context. Open weights. Tools and reasoning.",
    provider: "oss",
    efforts: ALL_EFFORTS,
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

const EFFORT_RANK: Record<ReasoningEffort, number> = { low: 0, medium: 1, high: 2 };

/** Nearest effort the model accepts. A tie keeps the higher effort. */
export function snapEffort(
  effort: ReasoningEffort,
  accepted: readonly ReasoningEffort[],
): ReasoningEffort {
  if (accepted.includes(effort) || accepted.length === 0) return effort;
  const target = EFFORT_RANK[effort];
  return [...accepted].sort((left, right) => {
    const distance = Math.abs(EFFORT_RANK[left] - target) - Math.abs(EFFORT_RANK[right] - target);
    if (distance !== 0) return distance;
    return EFFORT_RANK[right] - EFFORT_RANK[left];
  })[0];
}

export function isSupportedModel(id: string | null | undefined): id is string {
  return Boolean(id) && MODELS.some((entry) => entry.id === id);
}

function defaultModel(): ModelEntry {
  return MODELS.find((entry) => entry.id === DEFAULT_MODEL_ID) ?? MODELS[0];
}

function findModel(id: string): ModelEntry | undefined {
  return MODELS.find((entry) => entry.id === id);
}

function effortsFor(modelId: string): readonly ReasoningEffort[] {
  return findModel(modelId)?.efforts ?? ALL_EFFORTS;
}

const PROVIDER_ORDER = [...new Set(MODELS.map((entry) => entry.provider))];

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
  const activeModel = model ? (findModel(model) ?? defaultModel()) : null;
  const activeEffort = findEffort(reasoningEffort);

  function selectModel(id: string) {
    onModelChange(id);
    const accepted = effortsFor(id);
    if (accepted.length > 0 && !accepted.includes(reasoningEffort)) {
      onReasoningEffortChange(snapEffort(reasoningEffort, accepted));
    }
  }

  function handleOpenChange(next: boolean) {
    setOpen(next);
    if (!next) {
      setView("compact");
    }
  }

  const trigger = (
    <span className="inline-flex min-w-0 max-w-full [&>button]:rounded-full [&>button]:hover:bg-accent">
      <Button
        type="button"
        variant="outline-strong"
        size="xs"
        className="h-11 min-w-0 shrink"
        aria-label="Model and reasoning"
      >
        <span className="flex min-w-0 items-center gap-1.5 text-xs font-medium text-foreground">
          <span
            className={cn(
              "size-1.5 shrink-0 rounded-full",
              activeModel ? PROVIDER_DOT[activeModel.provider] : "bg-foreground"
            )}
            aria-hidden
          />
          <span className="truncate">{activeModel?.label || "Model"}</span>
          {activeModel && activeModel.efforts.length > 0 && (
            <>
              <span className="hidden text-muted-foreground sm:inline" aria-hidden>
                ·
              </span>
              <span className="hidden truncate text-muted-foreground sm:inline">
                {activeEffort.label}
              </span>
            </>
          )}
          <ChevronDown className="size-3.5 shrink-0 text-foreground" />
        </span>
      </Button>
    </span>
  );

  const body =
    view === "compact" ? (
      <CompactView
        activeModelId={model}
        activeEffort={activeEffort}
        onPickModel={(id) => {
          selectModel(id);
          setOpen(false);
        }}
        onConfigure={() => setView("full")}
      />
    ) : (
      <FullView
        activeModelId={model}
        activeEffort={reasoningEffort}
        onModelChange={selectModel}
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
        <div className="max-h-[min(32rem,70vh)] overflow-y-auto">{body}</div>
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
  const showEffort = effortsFor(activeModelId).length > 0;
  return (
    <div className="flex flex-col">
      <div className="flex flex-col px-1.5 pb-1.5">
        {PROVIDER_ORDER.map((provider) => (
          <div key={provider}>
            <div className="px-2 pb-1 pt-3 text-2xs font-medium uppercase tracking-wide text-muted-foreground">
              {PROVIDER_LABEL[provider]}
            </div>
            {MODELS.filter((entry) => entry.provider === provider).map((entry) => {
              const isActive = entry.id === activeModelId;
              return (
                <button
                  key={entry.id}
                  type="button"
                  data-model-id={entry.id}
                  aria-pressed={isActive}
                  onClick={() => onPickModel(entry.id)}
                  className={cn(
                    "group flex items-center gap-2.5 rounded-md px-2 py-2 text-left transition-colors",
                    "hover:bg-accent",
                    isActive && "bg-accent/60"
                  )}
                >
                  <span
                    className={cn("size-1.5 shrink-0 rounded-full", PROVIDER_DOT[entry.provider])}
                    aria-hidden
                  />
                  <span className="flex flex-1 items-baseline gap-1.5 truncate">
                    <span className="text-sm font-medium text-foreground">{entry.fullLabel}</span>
                    {isActive && showEffort && (
                      <span className="text-xs text-muted-foreground">· {activeEffort.label}</span>
                    )}
                  </span>
                  {isActive && <Check className="size-3.5 shrink-0 text-foreground" />}
                </button>
              );
            })}
          </div>
        ))}
      </div>
      <div className="border-t" />
      <button
        type="button"
        onClick={onConfigure}
        className="flex items-center justify-between gap-2 px-4 py-2.5 text-sm text-foreground transition-colors hover:bg-accent"
      >
        <span className="flex items-center gap-2">
          <Gauge className="size-3.5 text-muted-foreground" />
          Configure intelligence
        </span>
        <ChevronRight className="size-3.5 text-muted-foreground" />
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
  const availableEfforts = EFFORTS.filter((entry) =>
    effortsFor(activeModelId).includes(entry.id)
  );
  return (
    <div className="flex flex-col">
      <div className="flex items-center gap-2 border-b px-3 py-2.5">
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className="size-7 -ml-1"
          onClick={onBack}
          aria-label="Back"
        >
          <ArrowLeft className="size-3.5" />
        </Button>
        <div className="text-sm font-semibold text-foreground">Intelligence</div>
      </div>

      <div className="flex flex-col gap-1 px-1.5 pb-2">
        {PROVIDER_ORDER.map((provider) => (
          <div key={provider}>
            <div className="px-2 pb-1 pt-3 text-2xs font-medium uppercase tracking-wide text-muted-foreground">
              {PROVIDER_LABEL[provider]}
            </div>
            {MODELS.filter((entry) => entry.provider === provider).map((entry) => {
              const isActive = entry.id === activeModelId;
              return (
                <button
                  key={entry.id}
                  type="button"
                  data-model-id={entry.id}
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
                      "mt-1.5 size-1.5 shrink-0 rounded-full",
                      PROVIDER_DOT[entry.provider]
                    )}
                    aria-hidden
                  />
                  <span className="flex-1">
                    <span className="flex items-center justify-between gap-2">
                      <span className="text-sm font-medium text-foreground">{entry.fullLabel}</span>
                      {isActive && <Check className="size-3.5 text-foreground" />}
                    </span>
                    <span className="mt-0.5 block text-xs leading-snug text-muted-foreground">
                      {entry.description}
                    </span>
                  </span>
                </button>
              );
            })}
          </div>
        ))}
      </div>

      <div className="border-t px-3 pb-1 pt-3">
        <div className="text-2xs font-medium uppercase tracking-wide text-muted-foreground">
          Reasoning effort
        </div>
      </div>
      {availableEfforts.length === 0 ? (
        <div className="px-3 py-2 text-2xs leading-snug text-muted-foreground">
          This model has no reasoning-effort control. Chat omits that field.
        </div>
      ) : (
      <div className="flex flex-col gap-1 px-1.5 pb-2">
        {availableEfforts.map((entry) => {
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
                  "mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-md",
                  isActive ? "bg-primary-strong text-primary-foreground" : "bg-muted text-muted-foreground"
                )}
                aria-hidden
              >
                <Icon className="size-3" />
              </span>
              <span className="flex-1">
                <span className="flex items-center justify-between gap-2">
                  <span className="text-sm font-medium text-foreground">{entry.label}</span>
                  {isActive && <Check className="size-3.5 text-foreground" />}
                </span>
                <span className="mt-0.5 block text-xs leading-snug text-muted-foreground">
                  {entry.description}
                </span>
              </span>
            </button>
          );
        })}
      </div>
      )}
      {availableEfforts.length > 0 && (
        <div className="border-t px-3 py-2 text-2xs leading-snug text-muted-foreground">
          Heavier effort gives more thorough answers, but replies take longer.
        </div>
      )}
    </div>
  );
}
