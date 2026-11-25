import { cn } from "@/lib/utils";

const TOOL_MARK: Record<string, { src: string; label: string }> = {
  claude: { src: "/brand/tools/claude.svg", label: "Claude" },
  codex: { src: "/brand/tools/chatgpt.png", label: "ChatGPT" },
  grok: { src: "/brand/tools/grok.png", label: "Grok" },
};

/** Logo for a session tool. Unknown tools stay as their name. */
export function ToolMark({ tool, className }: { tool: string; className?: string }) {
  const mark = TOOL_MARK[tool];
  if (!mark) return <span className="capitalize">{tool}</span>;
  return (
    <img
      src={mark.src}
      alt={mark.label}
      data-testid="tool-mark"
      className={cn("size-3.5 object-contain", className)}
    />
  );
}

export function toolMarkLabel(tool: string): string {
  return TOOL_MARK[tool]?.label ?? tool;
}
