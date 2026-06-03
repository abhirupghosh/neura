"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import {
  ArrowLeft,
  CalendarDays,
  Mail,
  Figma,
  Loader2,
  MessageSquare,
  Rocket,
  UserRound,
} from "lucide-react";
import useSWR from "swr";

import { CompiledTruthStaleBanner } from "@/components/org-brain/compiled-truth-stale-banner";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { SourcePillGroup } from "@/components/ui/source-pill-group";
import type { SourceEvidence } from "@/components/ui/source-evidence";
import { getOrgBrainEntity } from "@/lib/api";
import type { OrgBrainEntity } from "@/lib/types";

type EntityPayload = OrgBrainEntity & Record<string, unknown>;

const PHASE_ONE_SOURCES = [
  {
    id: "teams",
    label: "Teams",
    sourceSystem: "teams",
    icon: MessageSquare,
    matches: ["teams", "microsoft_teams", "microsoft teams"],
  },
  {
    id: "outlook-calendar",
    label: "Outlook Calendar",
    sourceSystem: "outlook_calendar",
    icon: CalendarDays,
    matches: ["outlook_calendar", "outlook calendar", "calendar"],
  },
  {
    id: "outlook-mailbox",
    label: "Outlook Mailbox",
    sourceSystem: "outlook_mailbox",
    icon: Mail,
    matches: ["outlook_mailbox", "outlook mailbox", "mailbox"],
  },
  {
    id: "figma",
    label: "Figma",
    sourceSystem: "figma",
    icon: Figma,
    matches: ["figma"],
  },
  {
    id: "railway",
    label: "Railway",
    sourceSystem: "railway",
    icon: Rocket,
    matches: ["railway"],
  },
] as const;

const SOURCE_CONTAINER_KEYS = new Set([
  "activity",
  "entries",
  "events",
  "evidence",
  "provenance",
  "recent_activity",
  "recentActivity",
  "source_evidence",
  "sourceEvidence",
  "source_mix",
  "sourceMix",
  "source_systems",
  "sourceSystems",
  "sources",
  "timeline",
  "timeline_entries",
  "timelineEntries",
]);

const SOURCE_VALUE_KEYS = new Set([
  "adapter",
  "provider",
  "source",
  "source_label",
  "source_system",
  "sourceSystem",
  "system",
]);

export default function PersonProfilePage() {
  const { personId } = useParams<{ personId: string }>();
  const {
    data: entity,
    error,
    isLoading,
  } = useSWR<EntityPayload>(
    personId ? ["org-brain-person", personId] : null,
    () => getOrgBrainEntity(personId) as Promise<EntityPayload>
  );

  if (isLoading) {
    return (
      <div className="flex min-h-[320px] items-center justify-center text-sm text-muted-foreground">
        <Loader2 className="mr-2 size-4 animate-spin" aria-hidden />
        Loading profile
      </div>
    );
  }

  if (error || !entity) {
    return (
      <div className="space-y-6">
        <ProfileHeader personId={personId} />
        <Card>
          <CardContent className="py-10 text-sm text-muted-foreground">
            Profile data is not available yet.
          </CardContent>
        </Card>
      </div>
    );
  }

  const sourceEvidence = buildPhaseOneSourceEvidence(entity);
  const title = getTextProperty(entity.properties, ["title", "role"]);
  const email = getTextProperty(entity.properties, ["email", "email_address", "upn"]);
  const initials = initialsFor(entity.display_name || entity.slug || personId);

  return (
    <div className="space-y-6">
      <ProfileHeader personId={personId} />

      <CompiledTruthStaleBanner
        compiledTruthDirty={entity.compiled_truth_dirty}
        lastRefreshAt={entity.last_refresh_at}
      />

      <section className="flex flex-wrap items-center gap-4 rounded-lg border bg-card px-5 py-4 text-card-foreground">
        <Avatar className="size-14">
          <AvatarFallback className="text-base font-semibold">{initials}</AvatarFallback>
        </Avatar>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="truncate text-2xl font-semibold">
              {entity.display_name || personId}
            </h1>
            <Badge variant="secondary">{entity.entity_type}</Badge>
          </div>
          <p className="mt-1 text-sm text-muted-foreground">
            {title || email || entity.slug || personId}
          </p>
        </div>
      </section>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base">
            <UserRound className="size-4 text-muted-foreground" aria-hidden />
            Profile
          </CardTitle>
        </CardHeader>
        <CardContent>
          <dl className="grid gap-4 text-sm sm:grid-cols-2">
            <ProfileField label="Slug" value={entity.slug || personId} />
            <ProfileField label="Last refreshed" value={formatDate(entity.last_refresh_at)} />
            {title && <ProfileField label="Role" value={title} />}
            {email && <ProfileField label="Email" value={email} />}
          </dl>
        </CardContent>
      </Card>

      <section aria-labelledby="timeline-heading" className="space-y-3">
        <div>
          <h2 id="timeline-heading" className="text-lg font-semibold">
            Timeline
          </h2>
          <p className="text-sm text-muted-foreground">
            Phase 1 source signals attached to this profile.
          </p>
        </div>

        {sourceEvidence.length > 0 ? (
          <div className="space-y-2">
            {sourceEvidence.map((source) => {
              const config = PHASE_ONE_SOURCES.find(
                (item) => item.sourceSystem === source.sourceSystem
              );
              const Icon = config?.icon ?? UserRound;
              return (
                <Card key={source.id}>
                  <CardContent className="flex items-start gap-3 py-4">
                    <div className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-md bg-muted">
                      <Icon className="size-4 text-muted-foreground" aria-hidden />
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <p className="font-medium">{config?.label ?? source.sourceLabel}</p>
                        <SourcePillGroup
                          sources={[source]}
                          maxVisible={1}
                          drawerTitle={`${config?.label ?? "Source"} evidence`}
                          drawerDescription="Phase 1 profile integration source signal."
                          openOnHover={false}
                        />
                      </div>
                      <p className="mt-1 text-sm text-muted-foreground">
                        {source.excerpt}
                      </p>
                    </div>
                  </CardContent>
                </Card>
              );
            })}
          </div>
        ) : (
          <Card>
            <CardContent className="py-8 text-sm text-muted-foreground">
              No Phase 1 source signals are available for this profile yet.
            </CardContent>
          </Card>
        )}
      </section>
    </div>
  );
}

function ProfileHeader({ personId }: { personId: string }) {
  return (
    <div className="flex items-center gap-3">
      <Link href="/chat">
        <Button variant="ghost" size="icon" aria-label="Back to personal chat">
          <ArrowLeft className="size-4" aria-hidden />
        </Button>
      </Link>
      <div>
        <p className="text-sm font-medium text-muted-foreground">People</p>
        <p className="text-sm text-muted-foreground">{personId}</p>
      </div>
    </div>
  );
}

function ProfileField({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs font-medium uppercase text-muted-foreground">{label}</dt>
      <dd className="mt-1 truncate">{value}</dd>
    </div>
  );
}

function buildPhaseOneSourceEvidence(entity: EntityPayload): SourceEvidence[] {
  const tokens = [...collectSourceTokens(entity), ...collectSourceTokens(entity.properties)];

  return PHASE_ONE_SOURCES.flatMap((source) => {
    const hasSource = tokens.some((token) =>
      source.matches.some((match) => token.includes(match))
    );
    if (!hasSource) return [];

    return [
      {
        id: `${entity.id || entity.slug}-${source.id}`,
        sourceSystem: source.sourceSystem,
        sourceLabel: source.label,
        metadata: `Entity ${entity.slug || entity.id}`,
        timestamp: entity.updated_at || entity.last_refresh_at || undefined,
        excerpt: `${source.label} signal is present in the entity payload.`,
      },
    ];
  });
}

function collectSourceTokens(value: unknown, inSourceContext = false): string[] {
  if (typeof value === "string") return [normalizeToken(value)];
  if (Array.isArray(value)) {
    return value.flatMap((item) => collectSourceTokens(item, inSourceContext));
  }
  if (!isRecord(value)) return [];

  return Object.entries(value).flatMap(([key, nested]) => {
    const nextSourceContext = inSourceContext || SOURCE_CONTAINER_KEYS.has(key);
    const keyToken = inSourceContext ? [normalizeToken(key)] : [];
    if (nextSourceContext || SOURCE_VALUE_KEYS.has(key)) {
      return [...keyToken, ...collectSourceTokens(nested, nextSourceContext)];
    }
    return keyToken;
  });
}

function normalizeToken(value: string) {
  return value.trim().toLocaleLowerCase().replaceAll("-", "_");
}

function getTextProperty(
  properties: Record<string, unknown>,
  keys: string[]
): string | null {
  for (const key of keys) {
    const value = properties[key];
    if (typeof value === "string" && value.trim()) {
      return value;
    }
  }
  return null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function initialsFor(value: string) {
  const initials = value
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase())
    .join("");
  return initials || "P";
}

const PERSON_DATE_FORMATTER = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
});

function formatDate(value: string | null) {
  if (!value) return "Not refreshed";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return PERSON_DATE_FORMATTER.format(date);
}
