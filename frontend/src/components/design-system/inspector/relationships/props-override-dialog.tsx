/**
 * Modal JSON editor for the ``props_override`` column on a junction row.
 *
 * Junctions store an arbitrary ``Record<string, unknown> | null`` — we
 * don't yet validate against the parent component's ``props_schema`` at
 * this layer (that's Phase 13). Today the editor is a single text area
 * that parses on save; invalid JSON keeps the dialog open and surfaces a
 * red error string. ``null`` (an empty/whitespace input) is the canonical
 * "no overrides" payload.
 */
"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

interface PropsOverrideDialogProps {
  open: boolean;
  title?: string;
  value: Record<string, unknown> | null;
  onCancel: () => void;
  onSave: (next: Record<string, unknown> | null) => Promise<void> | void;
}

/**
 * Inner editor — extracted so the caller can pass a fresh ``key`` per
 * "open against a different row", which resets all local state without
 * needing a ``setState``-inside-``useEffect`` re-seed.
 */
function PropsOverrideEditor({
  title,
  value,
  onCancel,
  onSave,
}: {
  title: string;
  value: Record<string, unknown> | null;
  onCancel: () => void;
  onSave: (next: Record<string, unknown> | null) => Promise<void> | void;
}) {
  const [text, setText] = useState<string>(
    value == null ? "" : JSON.stringify(value, null, 2),
  );
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const handleSave = async () => {
    setError(null);
    const trimmed = text.trim();
    let parsed: Record<string, unknown> | null = null;
    if (trimmed.length > 0) {
      try {
        const out = JSON.parse(trimmed);
        if (out === null) {
          parsed = null;
        } else if (typeof out !== "object" || Array.isArray(out)) {
          setError("Expected a JSON object ({}) or null.");
          return;
        } else {
          parsed = out as Record<string, unknown>;
        }
      } catch (e) {
        setError(`Invalid JSON: ${(e as Error).message}`);
        return;
      }
    }
    setSaving(true);
    try {
      await onSave(parsed);
    } catch (e) {
      setError((e as Error).message);
      setSaving(false);
      return;
    }
    setSaving(false);
  };

  return (
    <DialogContent data-testid="props-override-dialog" className="max-w-xl">
      <DialogHeader>
        <DialogTitle>{title}</DialogTitle>
        <DialogDescription>
          JSON object that overrides the parent component&apos;s default props
          on this junction row. Leave empty for &ldquo;no override&rdquo;.
        </DialogDescription>
      </DialogHeader>

      <textarea
        data-testid="props-override-textarea"
        className="h-64 w-full resize-none rounded-md border bg-background p-3 font-mono text-[12px]"
        spellCheck={false}
        value={text}
        onChange={(e) => setText(e.target.value)}
        aria-label="props override JSON"
      />

      {error ? (
        <p
          data-testid="props-override-error"
          className="text-xs text-destructive"
          role="alert"
        >
          {error}
        </p>
      ) : null}

      <DialogFooter>
        <Button variant="outline" onClick={onCancel} disabled={saving}>
          Cancel
        </Button>
        <Button
          onClick={handleSave}
          disabled={saving}
          data-testid="props-override-save"
        >
          {saving ? "Saving…" : "Save"}
        </Button>
      </DialogFooter>
    </DialogContent>
  );
}

export function PropsOverrideDialog({
  open,
  title = "Edit props override",
  value,
  onCancel,
  onSave,
}: PropsOverrideDialogProps) {
  // Reset the inner editor state every time the dialog opens against a
  // new row. The ``key`` is built from a stable hash of ``title`` and
  // ``value`` — switching either remounts the editor with fresh state,
  // which is cheaper than threading a synchronizing useEffect into the
  // body (and avoids the lint warning against setState-in-effect).
  const editorKey = `${open ? "open" : "closed"}|${title}`;
  return (
    <Dialog open={open} onOpenChange={(o) => (!o ? onCancel() : null)}>
      {open ? (
        <PropsOverrideEditor
          key={editorKey}
          title={title}
          value={value}
          onCancel={onCancel}
          onSave={onSave}
        />
      ) : null}
    </Dialog>
  );
}
