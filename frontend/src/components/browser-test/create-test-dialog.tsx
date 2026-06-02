"use client";

import { useId, useRef, useState } from "react";
import { Plus, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import { createBrowserTest } from "@/lib/api";
import type { BrowserTestCredential } from "@/lib/types";

interface CreateTestDialogProps {
  credentials: BrowserTestCredential[];
  onCreated: () => void;
}

interface AssertionDraft {
  id: string;
  text: string;
}

export function CreateTestDialog({
  credentials,
  onCreated,
}: CreateTestDialogProps) {
  const idPrefix = useId();
  const assertionIdRef = useRef(0);
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [targetUrl, setTargetUrl] = useState("");
  const [instructions, setInstructions] = useState("");
  const [description, setDescription] = useState("");
  const [assertions, setAssertions] = useState<AssertionDraft[]>([]);
  const [newAssertion, setNewAssertion] = useState("");
  const [credentialId, setCredentialId] = useState<string | null>(null);
  const [tags, setTags] = useState<string[]>([]);
  const [newTag, setNewTag] = useState("");
  const [timeout, setTimeoutSec] = useState(120);
  const [submitting, setSubmitting] = useState(false);
  const nameId = `${idPrefix}-name`;
  const targetUrlId = `${idPrefix}-target-url`;
  const descriptionId = `${idPrefix}-description`;
  const instructionsId = `${idPrefix}-instructions`;
  const newAssertionId = `${idPrefix}-new-assertion`;
  const credentialIdId = `${idPrefix}-credential-id`;
  const newTagId = `${idPrefix}-new-tag`;
  const timeoutId = `${idPrefix}-timeout`;

  function addAssertion() {
    const text = newAssertion.trim();
    if (text) {
      const id = `${idPrefix}-assertion-${assertionIdRef.current}`;
      assertionIdRef.current += 1;
      setAssertions([...assertions, { id, text }]);
      setNewAssertion("");
    }
  }

  function addTag() {
    if (newTag.trim() && !tags.includes(newTag.trim())) {
      setTags([...tags, newTag.trim()]);
      setNewTag("");
    }
  }

  async function handleSubmit() {
    setSubmitting(true);
    try {
      await createBrowserTest({
        name,
        target_url: targetUrl,
        instructions,
        description,
        assertions: assertions.map((assertion) => assertion.text),
        credential_id: credentialId,
        timeout_seconds: timeout,
        tags,
      });
      setOpen(false);
      resetForm();
      onCreated();
    } finally {
      setSubmitting(false);
    }
  }

  function resetForm() {
    setName("");
    setTargetUrl("");
    setInstructions("");
    setDescription("");
    setAssertions([]);
    setCredentialId(null);
    setTags([]);
    setTimeoutSec(120);
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button size="sm">
          <Plus className="mr-2 size-4" />
          New Test
        </Button>
      </DialogTrigger>
      <DialogContent className="max-w-lg max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Create Browser Test</DialogTitle>
        </DialogHeader>
        <div className="space-y-4">
          <div>
            <label htmlFor={nameId} className="text-sm font-medium">
              Name
            </label>
            <Input
              id={nameId}
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Login page test"
            />
          </div>
          <div>
            <label htmlFor={targetUrlId} className="text-sm font-medium">
              Target URL
            </label>
            <Input
              id={targetUrlId}
              value={targetUrl}
              onChange={(e) => setTargetUrl(e.target.value)}
              placeholder="https://example.com/login"
            />
          </div>
          <div>
            <label htmlFor={descriptionId} className="text-sm font-medium">
              Description
            </label>
            <Input
              id={descriptionId}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Optional description"
            />
          </div>
          <div>
            <label htmlFor={instructionsId} className="text-sm font-medium">
              Instructions
            </label>
            <Textarea
              id={instructionsId}
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              placeholder="Navigate to the login page&#10;Click the Sign In button&#10;Verify the dashboard loads"
              rows={5}
            />
          </div>
          <div>
            <label htmlFor={newAssertionId} className="text-sm font-medium">
              Assertions
            </label>
            <div className="flex gap-2 mb-2">
              <Input
                id={newAssertionId}
                value={newAssertion}
                onChange={(e) => setNewAssertion(e.target.value)}
                placeholder='contains "Welcome"'
                onKeyDown={(e) => e.key === "Enter" && addAssertion()}
              />
              <Button size="sm" variant="secondary" onClick={addAssertion}>
                Add
              </Button>
            </div>
            <div className="flex gap-1 flex-wrap">
              {assertions.map((assertion) => (
                <Badge key={assertion.id} variant="outline" className="text-xs gap-1">
                  {assertion.text}
                  <button
                    type="button"
                    aria-label={`Remove assertion: ${assertion.text}`}
                    className="inline-flex size-3 items-center justify-center rounded-sm text-muted-foreground hover:text-foreground focus:outline-none focus:ring-1 focus:ring-ring"
                    onClick={() =>
                      setAssertions(assertions.filter((item) => item.id !== assertion.id))
                    }
                  >
                    <X className="size-3" />
                  </button>
                </Badge>
              ))}
            </div>
          </div>
          <div>
            <label htmlFor={credentialIdId} className="text-sm font-medium">
              Credential
            </label>
            <select
              id={credentialIdId}
              className="w-full rounded border px-3 py-2 text-sm bg-background"
              value={credentialId || ""}
              onChange={(e) => setCredentialId(e.target.value || null)}
            >
              <option value="">None</option>
              {credentials.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name} ({c.domain})
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor={newTagId} className="text-sm font-medium">
              Tags
            </label>
            <div className="flex gap-2 mb-2">
              <Input
                id={newTagId}
                value={newTag}
                onChange={(e) => setNewTag(e.target.value)}
                placeholder="smoke"
                onKeyDown={(e) => e.key === "Enter" && addTag()}
              />
              <Button size="sm" variant="secondary" onClick={addTag}>
                Add
              </Button>
            </div>
            <div className="flex gap-1 flex-wrap">
              {tags.map((t) => (
                <Badge key={t} variant="secondary" className="text-xs gap-1">
                  {t}
                  <button
                    type="button"
                    aria-label={`Remove tag: ${t}`}
                    className="inline-flex size-3 items-center justify-center rounded-sm text-muted-foreground hover:text-foreground focus:outline-none focus:ring-1 focus:ring-ring"
                    onClick={() => setTags(tags.filter((x) => x !== t))}
                  >
                    <X className="size-3" />
                  </button>
                </Badge>
              ))}
            </div>
          </div>
          <div>
            <label htmlFor={timeoutId} className="text-sm font-medium">
              Timeout (seconds)
            </label>
            <Input
              id={timeoutId}
              type="number"
              value={timeout}
              onChange={(e) => setTimeoutSec(Number(e.target.value))}
            />
          </div>
          <Button
            className="w-full"
            onClick={handleSubmit}
            disabled={!name || !targetUrl || !instructions || submitting}
          >
            Create Test
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
