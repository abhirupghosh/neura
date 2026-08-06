"use client";

import { Toaster as Sonner, type ToasterProps } from "sonner";
import { Loader2Icon } from "lucide-react";

import { Icon } from "@/components/ui/icon-registry";
import { useTheme } from "@/components/providers";

const Toaster = ({ ...props }: ToasterProps) => {
  const { resolvedTheme } = useTheme();

  return (
    <Sonner
      theme={resolvedTheme}
      className="toaster group"
      icons={{
        success: <Icon slug="circle-check" className="size-4" aria-hidden />,
        info: <Icon slug="info" className="size-4" aria-hidden />,
        warning: <Icon slug="alert-triangle" className="size-4" aria-hidden />,
        error: <Icon slug="octagon-x" className="size-4" aria-hidden />,
        loading: <Loader2Icon className="size-4 animate-spin" />,
      }}
      style={
        {
          "--normal-bg": "var(--popover)",
          "--normal-text": "var(--popover-foreground)",
          "--normal-border": "var(--border)",
          "--border-radius": "var(--radius)",
        } as React.CSSProperties
      }
      toastOptions={{
        classNames: {
          toast: "cn-toast",
        },
      }}
      {...props}
    />
  );
};

export { Toaster };
