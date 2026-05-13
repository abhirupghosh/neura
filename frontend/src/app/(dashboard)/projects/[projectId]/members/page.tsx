"use client";

import { useEffect, useMemo, useState } from "react";
import { useParams } from "next/navigation";
import { Search, ShieldCheck, Trash2, UserPlus } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  addProjectMember,
  listProjectMemberCandidates,
  listProjectMembers,
  removeProjectMember,
} from "@/lib/api";
import type { ProjectMember, ProjectMemberCandidate, ProjectRole } from "@/lib/types";
import { cn } from "@/lib/utils";

const ROLES: Array<{ value: ProjectRole; label: string; description: string }> = [
  { value: "owner", label: "Owner", description: "Full control" },
  { value: "editor", label: "Editor", description: "Create and chat" },
  { value: "viewer", label: "Viewer", description: "Read-only" },
];

function roleBadgeClass(role: ProjectRole): string {
  if (role === "owner") return "border-primary bg-primary text-primary-foreground";
  if (role === "editor") return "border-primary text-primary";
  return "border-border bg-muted text-muted-foreground";
}

function initials(member: Pick<ProjectMember, "name" | "email">): string {
  const label = member.name || member.email;
  return label
    .split(/[\s@.]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase())
    .join("");
}

export default function ProjectMembersPage() {
  const params = useParams();
  const projectId = params.projectId as string;
  const [members, setMembers] = useState<ProjectMember[]>([]);
  const [candidates, setCandidates] = useState<ProjectMemberCandidate[]>([]);
  const [query, setQuery] = useState("");
  const [selectedUserId, setSelectedUserId] = useState("");
  const [role, setRole] = useState<ProjectRole>("editor");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listProjectMembers(projectId)
      .then(setMembers)
      .catch((err) => setError(String(err)))
      .finally(() => setLoading(false));
  }, [projectId]);

  useEffect(() => {
    const handle = window.setTimeout(() => {
      listProjectMemberCandidates(projectId, query)
        .then(setCandidates)
        .catch(() => setCandidates([]));
    }, 180);
    return () => window.clearTimeout(handle);
  }, [projectId, query]);

  const ownerCount = useMemo(
    () => members.filter((member) => member.role === "owner").length,
    [members]
  );

  const selectedCandidate = candidates.find((candidate) => candidate.id === selectedUserId);

  async function refreshMembers() {
    setMembers(await listProjectMembers(projectId));
  }

  async function handleAdd() {
    const email = query.trim();
    if (!selectedUserId && !email) return;
    setSaving(true);
    setError(null);
    try {
      await addProjectMember(projectId, {
        user_id: selectedUserId || undefined,
        email: selectedUserId ? undefined : email,
        role,
      });
      setQuery("");
      setSelectedUserId("");
      await refreshMembers();
    } catch (err) {
      setError(String(err));
    } finally {
      setSaving(false);
    }
  }

  async function handleRemove(member: ProjectMember) {
    setSaving(true);
    setError(null);
    try {
      await removeProjectMember(projectId, member.user_id);
      await refreshMembers();
    } catch (err) {
      setError(String(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <TooltipProvider>
      <div className="space-y-5">
        <div className="flex flex-col gap-1">
          <h1 className="text-xl font-semibold text-foreground">Members</h1>
          <p className="text-sm text-muted-foreground">
            Share project chats, context, and connected tools with existing users.
          </p>
        </div>

        <div className="border-y border-border bg-card py-4">
          <div className="flex flex-col gap-3 lg:flex-row lg:items-end">
            <div className="min-w-0 flex-1 space-y-2">
              <label className="text-xs font-medium text-muted-foreground" htmlFor="member-search">
                Add member
              </label>
              <div className="relative">
                <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
                <Input
                  id="member-search"
                  className="pl-9"
                  placeholder="Search name or email"
                  value={query}
                  onChange={(event) => {
                    setQuery(event.target.value);
                    setSelectedUserId("");
                  }}
                />
              </div>
              {query && candidates.length > 0 && !selectedUserId && (
                <div className="max-h-44 overflow-auto rounded-md border border-border bg-popover shadow-sm">
                  {candidates.map((candidate) => (
                    <button
                      key={candidate.id}
                      type="button"
                      className="flex w-full items-center justify-between gap-3 px-3 py-2 text-left text-sm hover:bg-accent hover:text-accent-foreground"
                      onClick={() => {
                        setSelectedUserId(candidate.id);
                        setQuery(candidate.email);
                      }}
                    >
                      <span className="min-w-0">
                        <span className="block truncate font-medium text-foreground">
                          {candidate.name || candidate.email}
                        </span>
                        <span className="block truncate text-xs text-muted-foreground">
                          {candidate.email}
                        </span>
                      </span>
                      <Badge variant="outline" className="shrink-0 text-[10px]">
                        {candidate.role}
                      </Badge>
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div className="flex flex-wrap gap-2">
              {ROLES.map((entry) => (
                <button
                  key={entry.value}
                  type="button"
                  className={cn(
                    "h-9 rounded-md border px-3 text-left text-xs transition-colors",
                    role === entry.value
                      ? roleBadgeClass(entry.value)
                      : "border-border bg-card text-muted-foreground hover:bg-accent hover:text-accent-foreground"
                  )}
                  onClick={() => setRole(entry.value)}
                >
                  <span className="block font-medium">{entry.label}</span>
                </button>
              ))}
            </div>

            <Button
              type="button"
              className="h-9 shrink-0 gap-2"
              onClick={handleAdd}
              disabled={saving || (!selectedUserId && !query.trim())}
            >
              <UserPlus className="h-4 w-4" />
              Add
            </Button>
          </div>
          {selectedCandidate && (
            <p className="mt-2 text-xs text-muted-foreground">
              Selected {selectedCandidate.name || selectedCandidate.email}
            </p>
          )}
          {error && <p className="mt-3 text-sm text-destructive">{error}</p>}
        </div>

        <div className="overflow-hidden rounded-md border border-border bg-card">
          <div className="grid grid-cols-[1fr_120px_52px] border-b border-border bg-muted px-4 py-2 text-xs font-medium text-muted-foreground">
            <span>Member</span>
            <span>Role</span>
            <span className="text-right">Remove</span>
          </div>
          {loading ? (
            <div className="space-y-2 p-4">
              {[1, 2, 3].map((item) => (
                <div key={item} className="h-12 animate-pulse rounded bg-muted" />
              ))}
            </div>
          ) : members.length === 0 ? (
            <div className="p-8 text-center text-sm text-muted-foreground">No members yet</div>
          ) : (
            members.map((member) => {
              const lastOwner = member.role === "owner" && ownerCount <= 1;
              return (
                <div
                  key={member.user_id}
                  className="grid grid-cols-[1fr_120px_52px] items-center gap-3 border-b border-border px-4 py-3 last:border-b-0"
                >
                  <div className="flex min-w-0 items-center gap-3">
                    <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-primary text-xs font-medium text-primary-foreground">
                      {initials(member)}
                    </div>
                    <div className="min-w-0">
                      <div className="truncate text-sm font-medium text-foreground">
                        {member.name || member.email}
                      </div>
                      <div className="truncate text-xs text-muted-foreground">{member.email}</div>
                    </div>
                  </div>
                  <Badge variant="outline" className={cn("capitalize", roleBadgeClass(member.role))}>
                    {member.role === "owner" && <ShieldCheck className="h-3 w-3" />}
                    {member.role}
                  </Badge>
                  <div className="flex justify-end">
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <span>
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            className="h-8 w-8 text-muted-foreground"
                            disabled={saving || lastOwner}
                            onClick={() => handleRemove(member)}
                            aria-label={`Remove ${member.email}`}
                          >
                            <Trash2 className="h-4 w-4" />
                          </Button>
                        </span>
                      </TooltipTrigger>
                      {lastOwner && (
                        <TooltipContent side="left">
                          Add another owner before removing this one.
                        </TooltipContent>
                      )}
                    </Tooltip>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>
    </TooltipProvider>
  );
}
