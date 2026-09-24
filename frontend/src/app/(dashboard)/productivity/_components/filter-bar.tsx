"use client";

import { useMemo } from "react";

import { Input } from "@/components/ui/input";
import type { ProductivityPerson } from "@/lib/api/productivity";
import {
  GRAINS,
  GRAIN_LABELS,
  RANGE_LABELS,
  RANGE_PRESETS,
  type ProductivityFilters,
} from "@/lib/productivity-filters";

import { PeoplePicker } from "./people-picker";
import { Picker, Segmented } from "./picker";

export interface FilterBarShow {
  grain?: boolean;
  repo?: boolean;
  tool?: boolean;
}

interface Props {
  filters: ProductivityFilters;
  onChange: (patch: Partial<ProductivityFilters>) => void;
  canViewOthers: boolean;
  ownUserId: string | undefined;
  people: ProductivityPerson[];
  labelFor: (userId: string) => string;
  show: FilterBarShow;
  repoOptions?: string[];
  toolOptions?: string[];
}

const COMMON_TZ = [
  "UTC",
  "America/Los_Angeles",
  "America/New_York",
  "Europe/London",
  "Europe/Berlin",
  "Asia/Kolkata",
  "Asia/Singapore",
];

function browserTz(): string | undefined {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone;
  } catch {
    return undefined;
  }
}

const ANY = "";
const NO_OPTIONS: string[] = [];

/** One filter bar for every productivity page; every value lives in the URL. */
export function FilterBar({
  filters,
  onChange,
  canViewOthers,
  ownUserId,
  people,
  labelFor,
  show,
  repoOptions = NO_OPTIONS,
  toolOptions = NO_OPTIONS,
}: Props) {
  const tzOptions = useMemo(() => {
    const set = new Set<string>(COMMON_TZ);
    const b = browserTz();
    if (b) set.add(b);
    set.add(filters.tz);
    return Array.from(set);
  }, [filters.tz]);

  const repoChoices = useMemo(() => {
    const base = [ANY, ...repoOptions];
    return filters.repo && !base.includes(filters.repo) ? [...base, filters.repo] : base;
  }, [repoOptions, filters.repo]);
  const toolChoices = useMemo(() => {
    const base = [ANY, ...toolOptions];
    return filters.tool && !base.includes(filters.tool) ? [...base, filters.tool] : base;
  }, [toolOptions, filters.tool]);

  return (
    <div
      role="group"
      aria-label="Filters"
      className="flex flex-wrap items-center gap-x-4 gap-y-3 rounded-2xl border bg-card/50 p-3 sm:p-4"
    >
      {canViewOthers ? (
        <PeoplePicker
          value={filters.people}
          people={people}
          ownUserId={ownUserId}
          labelFor={labelFor}
          onChange={(p) => onChange({ people: p })}
        />
      ) : null}

      <Segmented
        label="Range"
        value={filters.range}
        options={RANGE_PRESETS}
        optionLabel={(r) => RANGE_LABELS[r]}
        onChange={(range) => onChange({ range })}
      />

      {filters.range === "custom" ? (
        <div className="flex items-center gap-2">
          <Input
            type="date"
            aria-label="From date"
            className="h-9 w-36"
            value={filters.from ?? ""}
            max={filters.to}
            onChange={(e) => onChange({ from: e.target.value || undefined })}
          />
          <span className="text-xs text-muted-foreground">to</span>
          <Input
            type="date"
            aria-label="To date"
            className="h-9 w-36"
            value={filters.to ?? ""}
            min={filters.from}
            onChange={(e) => onChange({ to: e.target.value || undefined })}
          />
        </div>
      ) : null}

      {show.grain ? (
        <Segmented
          label="Grain"
          value={filters.grain}
          options={GRAINS}
          optionLabel={(g) => GRAIN_LABELS[g]}
          onChange={(grain) => onChange({ grain })}
        />
      ) : null}

      <Picker
        label="Timezone"
        value={filters.tz}
        options={tzOptions}
        optionLabel={(t) => t}
        onChange={(tz) => onChange({ tz })}
      />

      {show.repo ? (
        <Picker
          label="Repo"
          value={filters.repo ?? ANY}
          options={repoChoices}
          optionLabel={(r) => r || "Any"}
          onChange={(r) => onChange({ repo: r || undefined })}
        />
      ) : null}

      {show.tool ? (
        <Picker
          label="Tool"
          value={filters.tool ?? ANY}
          options={toolChoices}
          optionLabel={(t) => t || "Any"}
          onChange={(t) => onChange({ tool: t || undefined })}
        />
      ) : null}
    </div>
  );
}
