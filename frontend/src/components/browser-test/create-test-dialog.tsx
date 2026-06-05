"use client";

import { useId, useReducer, useRef, useState } from "react";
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

interface FormState {
  name: string;
  targetUrl: string;
  instructions: string;
  description: string;
  assertions: AssertionDraft[];
  newAssertion: string;
  credentialId: string | null;
  tags: string[];
  newTag: string;
  timeout: number;
}

type FormAction =
  | { type: "SET_NAME"; value: string }
  | { type: "SET_TARGET_URL"; value: string }
  | { type: "SET_INSTRUCTIONS"; value: string }
  | { type: "SET_DESCRIPTION"; value: string }
  | { type: "ADD_ASSERTION"; id: string; text: string }
  | { type: "REMOVE_ASSERTION"; id: string }
  | { type: "SET_NEW_ASSERTION"; value: string }
  | { type: "SET_CREDENTIAL_ID"; value: string | null }
  | { type: "ADD_TAG"; tag: string }
  | { type: "REMOVE_TAG"; tag: string }
  | { type: "SET_NEW_TAG"; value: string }
  | { type: "SET_TIMEOUT"; value: number }
  | { type: "RESET" };

const INITIAL_FORM: FormState = {
  name: "",
  targetUrl: "",
  instructions: "",
  description: "",
  assertions: [],
  newAssertion: "",
  credentialId: null,
  tags: [],
  newTag: "",
  timeout: 120,
};

function formReducer(state: FormState, action: FormAction): FormState {
  switch (action.type) {
    case "SET_NAME":
      return { ...state, name: action.value };
    case "SET_TARGET_URL":
      return { ...state, targetUrl: action.value };
    case "SET_INSTRUCTIONS":
      return { ...state, instructions: action.value };
    case "SET_DESCRIPTION":
      return { ...state, description: action.value };
    case "ADD_ASSERTION":
      return {
        ...state,
        assertions: [...state.assertions, { id: action.id, text: action.text }],
        newAssertion: "",
      };
    case "REMOVE_ASSERTION":
      return { ...state, assertions: state.assertions.filter((a) => a.id !== action.id) };
    case "SET_NEW_ASSERTION":
      return { ...state, newAssertion: action.value };
    case "SET_CREDENTIAL_ID":
      return { ...state, credentialId: action.value };
    case "ADD_TAG":
      return { ...state, tags: [...state.tags, action.tag], newTag: "" };
    case "REMOVE_TAG":
      return { ...state, tags: state.tags.filter((t) => t !== action.tag) };
    case "SET_NEW_TAG":
      return { ...state, newTag: action.value };
    case "SET_TIMEOUT":
      return { ...state, timeout: action.value };
    case "RESET":
      return INITIAL_FORM;
  }
}

export function CreateTestDialog({
  credentials,
  onCreated,
}: CreateTestDialogProps) {
  const idPrefix = useId();
  const assertionIdRef = useRef(0);
  const [open, setOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [form, dispatch] = useReducer(formReducer, INITIAL_FORM);
  const nameId = `${idPrefix}-name`;
  const targetUrlId = `${idPrefix}-target-url`;
  const descriptionId = `${idPrefix}-description`;
  const instructionsId = `${idPrefix}-instructions`;
  const newAssertionId = `${idPrefix}-new-assertion`;
  const credentialIdId = `${idPrefix}-credential-id`;
  const newTagId = `${idPrefix}-new-tag`;
  const timeoutId = `${idPrefix}-timeout`;

  function addAssertion() {
    const text = form.newAssertion.trim();
    if (text) {
      const id = `${idPrefix}-assertion-${assertionIdRef.current}`;
      assertionIdRef.current += 1;
      dispatch({ type: "ADD_ASSERTION", id, text });
    }
  }

  function addTag() {
    const tag = form.newTag.trim();
    if (tag && !form.tags.includes(tag)) {
      dispatch({ type: "ADD_TAG", tag });
    }
  }

  async function handleSubmit() {
    setSubmitting(true);
    try {
      await createBrowserTest({
        name: form.name,
        target_url: form.targetUrl,
        instructions: form.instructions,
        description: form.description,
        assertions: form.assertions.map((assertion) => assertion.text),
        credential_id: form.credentialId,
        timeout_seconds: form.timeout,
        tags: form.tags,
      });
      setOpen(false);
      dispatch({ type: "RESET" });
      onCreated();
    } finally {
      setSubmitting(false);
    }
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
              value={form.name}
              onChange={(e) => dispatch({ type: "SET_NAME", value: e.target.value })}
              placeholder="Login page test"
            />
          </div>
          <div>
            <label htmlFor={targetUrlId} className="text-sm font-medium">
              Target URL
            </label>
            <Input
              id={targetUrlId}
              value={form.targetUrl}
              onChange={(e) => dispatch({ type: "SET_TARGET_URL", value: e.target.value })}
              placeholder="https://example.com/login"
            />
          </div>
          <div>
            <label htmlFor={descriptionId} className="text-sm font-medium">
              Description
            </label>
            <Input
              id={descriptionId}
              value={form.description}
              onChange={(e) => dispatch({ type: "SET_DESCRIPTION", value: e.target.value })}
              placeholder="Optional description"
            />
          </div>
          <div>
            <label htmlFor={instructionsId} className="text-sm font-medium">
              Instructions
            </label>
            <Textarea
              id={instructionsId}
              value={form.instructions}
              onChange={(e) => dispatch({ type: "SET_INSTRUCTIONS", value: e.target.value })}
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
                value={form.newAssertion}
                onChange={(e) =>
                  dispatch({ type: "SET_NEW_ASSERTION", value: e.target.value })
                }
                placeholder='contains "Welcome"'
                onKeyDown={(e) => e.key === "Enter" && addAssertion()}
              />
              <Button size="sm" variant="secondary" onClick={addAssertion}>
                Add
              </Button>
            </div>
            <div className="flex gap-1 flex-wrap">
              {form.assertions.map((assertion) => (
                <Badge key={assertion.id} variant="outline" className="text-xs gap-1">
                  {assertion.text}
                  <button
                    type="button"
                    aria-label={`Remove assertion: ${assertion.text}`}
                    className="inline-flex size-3 items-center justify-center rounded-sm text-muted-foreground hover:text-foreground focus:outline-none focus:ring-1 focus:ring-ring"
                    onClick={() => dispatch({ type: "REMOVE_ASSERTION", id: assertion.id })}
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
              value={form.credentialId || ""}
              onChange={(e) =>
                dispatch({ type: "SET_CREDENTIAL_ID", value: e.target.value || null })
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
            <label htmlFor={newTagId} className="text-sm font-medium">
              Tags
            </label>
            <div className="flex gap-2 mb-2">
              <Input
                id={newTagId}
                value={form.newTag}
                onChange={(e) => dispatch({ type: "SET_NEW_TAG", value: e.target.value })}
                placeholder="smoke"
                onKeyDown={(e) => e.key === "Enter" && addTag()}
              />
              <Button size="sm" variant="secondary" onClick={addTag}>
                Add
              </Button>
            </div>
            <div className="flex gap-1 flex-wrap">
              {form.tags.map((t) => (
                <Badge key={t} variant="secondary" className="text-xs gap-1">
                  {t}
                  <button
                    type="button"
                    aria-label={`Remove tag: ${t}`}
                    className="inline-flex size-3 items-center justify-center rounded-sm text-muted-foreground hover:text-foreground focus:outline-none focus:ring-1 focus:ring-ring"
                    onClick={() => dispatch({ type: "REMOVE_TAG", tag: t })}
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
              value={form.timeout}
              onChange={(e) =>
                dispatch({ type: "SET_TIMEOUT", value: Number(e.target.value) })
              }
            />
          </div>
          <Button
            className="w-full"
            onClick={handleSubmit}
            disabled={!form.name || !form.targetUrl || !form.instructions || submitting}
          >
            Create Test
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
