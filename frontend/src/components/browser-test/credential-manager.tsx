"use client";

import { useState } from "react";
import { KeyRound, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { useIsMobile } from "@/hooks/use-is-mobile";
import type { BrowserTestCredential } from "@/lib/types";
import { createCredential, deleteCredential } from "@/lib/api";

interface CredentialManagerProps {
  credentials: BrowserTestCredential[];
  onRefresh: () => void;
}

export function CredentialManager(props: CredentialManagerProps) {
  const isMobile = useIsMobile();
  // Browser-test credentials store passwords plaintext-then-encrypted at rest
  // and pop a virtual keyboard on phones, which makes the form a finger-typing
  // hazard. Lock down the trigger entirely on mobile and tell the user where
  // to go. The Sheet content is desktop-only.
  if (isMobile) {
    return (
      <Button
        size="sm"
        variant="outline"
        disabled
        title="Credential management is desktop-only — open on a screen >=768px wide"
        data-testid="browser-test-credentials-mobile-block"
      >
        <KeyRound className="mr-2 h-4 w-4" />
        Credentials (desktop)
      </Button>
    );
  }
  return <CredentialManagerInner {...props} />;
}

function CredentialManagerInner({
  credentials,
  onRefresh,
}: CredentialManagerProps) {

  const [name, setName] = useState("");
  const [domain, setDomain] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);

  async function handleCreate() {
    setSubmitting(true);
    try {
      await createCredential({ name, domain, username, password });
      setName("");
      setDomain("");
      setUsername("");
      setPassword("");
      onRefresh();
    } finally {
      setSubmitting(false);
    }
  }

  async function handleDelete(credId: string) {
    await deleteCredential(credId);
    onRefresh();
  }

  return (
    <Sheet>
      <SheetTrigger asChild>
        <Button size="sm" variant="outline">
          <KeyRound className="mr-2 h-4 w-4" />
          Credentials
        </Button>
      </SheetTrigger>
      <SheetContent>
        <SheetHeader>
          <SheetTitle>Manage Credentials</SheetTitle>
        </SheetHeader>
        <div className="mt-4 space-y-4">
          <div className="space-y-2">
            <Input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Credential name"
            />
            <Input
              value={domain}
              onChange={(e) => setDomain(e.target.value)}
              placeholder="Domain (e.g. app.example.com)"
            />
            <Input
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="Username / email"
            />
            <Input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Password"
            />
            <Button
              className="w-full"
              size="sm"
              onClick={handleCreate}
              disabled={!name || !domain || !username || !password || submitting}
            >
              Add Credential
            </Button>
          </div>

          <ScrollArea className="h-[400px]">
            <div className="space-y-2">
              {credentials.map((cred) => (
                <div
                  key={cred.id}
                  className="flex items-center justify-between rounded border p-3"
                >
                  <div>
                    <p className="text-sm font-medium">{cred.name}</p>
                    <p className="text-xs text-muted-foreground">
                      {cred.domain}
                    </p>
                  </div>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => handleDelete(cred.id)}
                  >
                    <Trash2 className="h-4 w-4 text-muted-foreground" />
                  </Button>
                </div>
              ))}
              {credentials.length === 0 && (
                <p className="py-4 text-center text-xs text-muted-foreground">
                  No credentials stored
                </p>
              )}
            </div>
          </ScrollArea>
        </div>
      </SheetContent>
    </Sheet>
  );
}
