"use client";

import { useState } from "react";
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

export function CreateTestDialog({
  credentials,
  onCreated,
}: CreateTestDialogProps) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [targetUrl, setTargetUrl] = useState("");
  const [instructions, setInstructions] = useState("");
  const [description, setDescription] = useState("");
  const [assertions, setAssertions] = useState<string[]>([]);
  const [newAssertion, setNewAssertion] = useState("");
  const [credentialId, setCredentialId] = useState<string | null>(null);
  const [tags, setTags] = useState<string[]>([]);
  const [newTag, setNewTag] = useState("");
  const [timeout, setTimeoutSec] = useState(120);
  const [submitting, setSubmitting] = useState(false);

  function addAssertion() {
    if (newAssertion.trim()) {
      setAssertions([...assertions, newAssertion.trim()]);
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
        assertions,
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
          <Plus className="mr-2 h-4 w-4" />
          New Test
        </Button>
      </DialogTrigger>
      <DialogContent className="max-w-lg max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Create Browser Test</DialogTitle>
        </DialogHeader>
        <div className="space-y-4">
          <div>
            <label className="text-sm font-medium">Name</label>
            <Input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Login page test"
            />
          </div>
          <div>
            <label className="text-sm font-medium">Target URL</label>
            <Input
              value={targetUrl}
              onChange={(e) => setTargetUrl(e.target.value)}
              placeholder="https://example.com/login"
            />
          </div>
          <div>
            <label className="text-sm font-medium">Description</label>
            <Input
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Optional description"
            />
          </div>
          <div>
            <label className="text-sm font-medium">Instructions</label>
            <Textarea
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              placeholder="Navigate to the login page&#10;Click the Sign In button&#10;Verify the dashboard loads"
              rows={5}
            />
          </div>
          <div>
            <label className="text-sm font-medium">Assertions</label>
            <div className="flex gap-2 mb-2">
              <Input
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
              {assertions.map((a, i) => (
                <Badge key={i} variant="outline" className="text-xs gap-1">
                  {a}
                  <X
                    className="h-3 w-3 cursor-pointer"
                    onClick={() =>
                      setAssertions(assertions.filter((_, j) => j !== i))
                    }
                  />
                </Badge>
              ))}
            </div>
          </div>
          <div>
            <label className="text-sm font-medium">Credential</label>
            <select
              className="w-full rounded border px-3 py-2 text-sm bg-background"
              value={credentialId || ""}
              onChange={(e) =>
                setCredentialId(e.target.value || null)
              }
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
            <label className="text-sm font-medium">Tags</label>
            <div className="flex gap-2 mb-2">
              <Input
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
                  <X
                    className="h-3 w-3 cursor-pointer"
                    onClick={() => setTags(tags.filter((x) => x !== t))}
                  />
                </Badge>
              ))}
            </div>
          </div>
          <div>
            <label className="text-sm font-medium">Timeout (seconds)</label>
            <Input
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
