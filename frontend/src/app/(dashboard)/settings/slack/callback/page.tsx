"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";

function CallbackHandler() {
  const searchParams = useSearchParams();
  const [status, setStatus] = useState<"loading" | "success" | "error">(
    "loading"
  );
  const [message, setMessage] = useState("Connecting to Slack...");

  useEffect(() => {
    const code = searchParams.get("code");
    const state = searchParams.get("state");

    if (!code || !state) {
      queueMicrotask(() => {
        setStatus("error");
        setMessage("Missing authorization code or state parameter.");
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
        {status === "loading" && (
          <div className="h-8 w-8 mx-auto animate-spin rounded-full border-4 border-primary border-t-transparent" />
        )}
        {status === "success" && (
          <div className="text-green-600 text-lg font-medium">Connected</div>
        )}
        {status === "error" && (
          <div className="text-red-600 text-lg font-medium">Error</div>
        )}
        <p className="text-muted-foreground">{message}</p>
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
