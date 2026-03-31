"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams, useRouter } from "next/navigation";

function CallbackHandler() {
  const searchParams = useSearchParams();
  const router = useRouter();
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

    fetch(
      `/api/proxy/slack/oauth/callback?code=${encodeURIComponent(code)}&state=${encodeURIComponent(state)}`,
      { redirect: "manual" }
    )
      .then(async (res) => {
        // Backend may return a redirect when return_to is set.
        // With redirect: "manual", we handle it ourselves instead of
        // auto-following (which would give us HTML instead of JSON).
        if (res.type === "opaqueredirect" || (res.status >= 300 && res.status < 400)) {
          const location = res.headers.get("Location") || "/settings";
          // The redirect URL includes ?slack=confirm&oauth_code=... which
          // the settings page handles via its own confirm flow.
          router.replace(location);
          return;
        }

        if (!res.ok) {
          const body = await res.text().catch(() => "");
          throw new Error(body || res.statusText || `HTTP ${res.status}`);
        }
        const data = await res.json();

        // The callback stores tokens in Redis under a confirmation code.
        // We must call /confirm to persist them to the database.
        if (data.oauth_code) {
          const confirmRes = await fetch("/api/proxy/slack/oauth/confirm", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ oauth_code: data.oauth_code }),
          });
          if (!confirmRes.ok) {
            const body = await confirmRes.text().catch(() => "");
            throw new Error(body || `Confirm failed: HTTP ${confirmRes.status}`);
          }
          const confirmData = await confirmRes.json();
          setStatus("success");
          setMessage(
            `Connected! Slack workspace: ${confirmData.slack_team_name || data.slack_team_name || "unknown"}`
          );
        } else {
          setStatus("success");
          setMessage(
            `Connected! Slack workspace: ${data.slack_team_name || "unknown"}`
          );
        }
        setTimeout(() => router.push("/settings"), 2000);
      })
      .catch((err) => {
        setStatus("error");
        setMessage(`Connection failed: ${err.message}`);
      });
  }, [searchParams, router]);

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
