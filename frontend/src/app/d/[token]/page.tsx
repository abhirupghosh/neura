"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { ArrowLeft, FileWarning, Loader2 } from "lucide-react";
import { documentContentByTokenProxyPath } from "@/lib/api";

type LoadState = "loading" | "ready" | "not-found";

export default function SharedDocumentPage() {
  const params = useParams();
  const token = params.token as string;
  const contentUrl = documentContentByTokenProxyPath(token);

  const [state, setState] = useState<LoadState>("loading");

  // Probe the proxy content endpoint before mounting the iframe so we can
  // distinguish a viewable document from a 404 / no-access response (the proxy
  // is auth-gated server-side, so an unauthorized viewer also lands here).
  useEffect(() => {
    let cancelled = false;
    fetch(contentUrl, { method: "GET" })
      .then((res) => {
        if (cancelled) return;
        setState(res.ok ? "ready" : "not-found");
      })
      .catch(() => {
        if (!cancelled) setState("not-found");
      });
    return () => {
      cancelled = true;
    };
  }, [contentUrl]);

  return (
    <div className="flex h-dvh flex-col bg-background">
      <header className="flex shrink-0 items-center gap-3 border-b px-4 py-2.5">
        <Link
          href="/"
          className="inline-flex items-center gap-1.5 text-sm font-medium text-muted-foreground transition-colors hover:text-foreground"
        >
          <ArrowLeft className="size-4" />
          Back
        </Link>
        <span className="text-sm text-muted-foreground">Shared document</span>
      </header>

      <div className="min-h-0 flex-1">
        {state === "loading" && (
          <div className="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" />
            Loading document…
          </div>
        )}

        {state === "not-found" && (
          <div className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center">
            <div className="flex size-10 items-center justify-center rounded-full border bg-muted text-muted-foreground">
              <FileWarning className="size-5" />
            </div>
            <p className="text-sm font-medium text-foreground">
              Document not found or you don&apos;t have access
            </p>
            <p className="max-w-sm text-xs leading-5 text-muted-foreground">
              The link may be invalid, the document may have been deleted, or it
              may be restricted to project members.
            </p>
          </div>
        )}

        {state === "ready" && (
          <iframe
            src={contentUrl}
            title="Shared document"
            // Allow internal (project) docs to render scripts/styles/visuals,
            // but deliberately omit allow-same-origin so the framed document
            // runs in an opaque origin and cannot reach the app's cookies/DOM.
            // The server response also carries a CSP `sandbox` directive as a
            // second, navigation-proof layer. Public docs are sanitized
            // server-side, so allow-scripts is a no-op for them.
            sandbox="allow-scripts allow-popups allow-forms allow-modals allow-downloads"
            className="size-full border-0"
          />
        )}
      </div>
    </div>
  );
}
