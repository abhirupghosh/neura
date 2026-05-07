"use client";

const ERROR_COPY: Record<string, string> = {
  context_length_exceeded: "The conversation is too long. Trim the message or start a fresh chat.",
  rate_limit_exceeded: "The model is rate limited. Wait briefly and retry.",
  invalid_credentials: "OpenRouter credentials are missing or invalid.",
  insufficient_credits: "OpenRouter credits are exhausted.",
  model_unavailable: "The selected model is temporarily unavailable.",
  tool_budget_exceeded: "The tool-call budget was exceeded.",
};

export function ErrorBanner({ errorType, message }: { errorType: string; message?: string }) {
  return (
    <div className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
      {ERROR_COPY[errorType] || message || "The chat request failed."}
    </div>
  );
}
