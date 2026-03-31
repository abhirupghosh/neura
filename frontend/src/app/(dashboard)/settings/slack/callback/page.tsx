"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";

function CallbackHandler() {
  const searchParams = useSearchParams();
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const code = searchParams.get("code");
    const state = searchParams.get("state");

    if (!code || !state) {
      queueMicrotask(() => {
        setError("Missing authorization code or state parameter.");
      });
      return;
    }

    // Navigate directly to the backend callback endpoint. The browser
    // follows the redirect naturally, landing on /settings with
    // ?slack=confirm&oauth_code=... which SlackToast picks up to finalize.
    // Using fetch() here is broken: redirect:"manual" produces an opaque
    // response with empty headers, so Location is inaccessible.
    window.location.href =
      `/api/proxy/slack/oauth/callback` +
      `?code=${encodeURIComponent(code)}&state=${encodeURIComponent(state)}`;
  }, [searchParams]);

  return (
    <div className="flex min-h-[50vh] items-center justify-center">
      <div className="text-center space-y-4">
        {error ? (
          <>
            <div className="text-red-600 text-lg font-medium">Error</div>
            <p className="text-muted-foreground">{error}</p>
          </>
        ) : (
          <>
            <div className="h-8 w-8 mx-auto animate-spin rounded-full border-4 border-primary border-t-transparent" />
            <p className="text-muted-foreground">Connecting to Slack...</p>
          </>
        )}
      </div>
    </div>
  );
}

export default function SlackCallbackPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-[50vh] items-center justify-center">
          <div className="h-8 w-8 animate-spin rounded-full border-4 border-primary border-t-transparent" />
        </div>
      }
    >
      <CallbackHandler />
    </Suspense>
  );
}
