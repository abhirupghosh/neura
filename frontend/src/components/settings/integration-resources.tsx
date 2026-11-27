"use client";

import useSWR from "swr";
import { getSlackChannels } from "@/lib/api";

export { GitHubReposList } from "@/components/settings/github-repos-list";

export function SlackChannelsList() {
  const { data: channels, isLoading } = useSWR(
    "slack-channels",
    getSlackChannels,
  );

  if (isLoading) {
    return (
      <div className="text-sm text-muted-foreground">Loading channels</div>
    );
  }
  if (!channels?.length) {
    return (
      <p className="text-sm text-muted-foreground">No Slack channels connected.</p>
    );
  }

  return (
    <div className="rounded-md border">
      <div className="px-3 py-2 border-b bg-muted/50">
        <p className="text-xs font-medium text-muted-foreground">
          {channels.length} channel{channels.length !== 1 ? "s" : ""} available
        </p>
      </div>
      <div className="divide-y max-h-48 overflow-y-auto">
        {channels.map((channel) => (
          <div
            key={channel.id}
            className="px-3 py-2 flex items-center justify-between text-sm"
          >
            <div className="flex items-center gap-2">
              <span>
                {channel.is_private ? (
                  <svg
                    className="inline-block size-3.5 mr-0.5 text-muted-foreground"
                    fill="none"
                    stroke="currentColor"
                    viewBox="0 0 24 24"
                  >
                    <rect
                      x="3"
                      y="11"
                      width="18"
                      height="11"
                      rx="2"
                      ry="2"
                    />
                    <path d="M7 11V7a5 5 0 0 1 10 0v4" />
                  </svg>
                ) : (
                  "#"
                )}{" "}
                {channel.name}
              </span>
            </div>
            <span className="text-xs text-muted-foreground">
              {channel.num_members} member
              {channel.num_members !== 1 ? "s" : ""}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
