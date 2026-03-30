"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams, useRouter } from "next/navigation";

function CallbackHandler() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const [status, setStatus] = useState<"loading" | "success" | "error">(
    "loading"
  );
  const [message, setMessage] = useState("Connecting to Linear...");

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

    // Call the backend callback endpoint
    fetch(`/api/proxy/linear/oauth/callback?code=${encodeURIComponent(code)}&state=${encodeURIComponent(state)}`)
      .then(async (res) => {
        if (!res.ok) {
          const body = await res.text().catch(() => "");
          throw new Error(body || res.statusText || `HTTP ${res.status}`);
        }
        const data = await res.json();
        setStatus("success");
        setMessage(
          `Connected! Linear user: ${data.linear_user_id || "unknown"}`
        );
        // Redirect after a brief delay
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

export default function LinearCallbackPage() {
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
