import { plugin as shadcn } from "@shadcn/lint";
import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  // Override default ignores of eslint-config-next.
  globalIgnores([
    // Default ignores of eslint-config-next:
    ".next/**",
    "out/**",
    "build/**",
    "next-env.d.ts",
  ]),
  {
    files: ["**/*.{js,jsx,ts,tsx}"],
    plugins: { shadcn },
    settings: {
      shadcn: {
        ui: "@/components/ui",
        note: "Semantic tokens live in frontend/DESIGN.md. Color is for status and external sources.",
      },
    },
    rules: {
      "shadcn/no-raw-colors": [
        "error",
        {
          message:
            "Use a semantic token for {{className}}. See frontend/DESIGN.md.",
        },
      ],
      // Layout (placement, visibility, width, height) stays on the caller.
      // Spacing, type, shape, color, and motion stay on the component,
      // except the frames and text slots below, which exist to be composed.
      "shadcn/no-restyle": [
        "error",
        {
          allow: ["layout"],
          contracts: [
            {
              pattern:
                "^(SheetContent|SheetHeader|PopoverContent|TabsContent|TabsList|Tabs|Card|CardContent|CardHeader|DialogContent|DialogHeader|DrawerContent|DrawerHeader|ScrollArea|Collapsible|CollapsibleContent|CollapsibleTrigger|EmptyState)$",
              allow: ["layout", "spacing", "shape"],
            },
            {
              pattern:
                "^(SheetTitle|DialogTitle|CardTitle|SheetDescription|DrawerTitle|DrawerDescription|DropdownMenuLabel|TableCell|TableHead|TableHeader)$",
              allow: ["layout", "typography", "spacing", "feel-tabular"],
            },
            {
              pattern: "^Button$",
              allow: ["layout", "feel-press", "feel-hit", "feel-lift"],
            },
            {
              pattern: "^Badge$",
              allow: ["layout", "feel-tabular"],
            },
            {
              pattern: "^(Avatar|AvatarFallback)$",
              allow: ["layout", "feel-image-outline"],
            },
          ],
        },
      ],
      "shadcn/no-arbitrary-values": ["error", { allow: ["layout"] }],
      "shadcn/no-inline-styles": "error",
      "shadcn/no-unknown-classes": "error",
      "shadcn/require-static-classes": "error",
    },
  },
  {
    // Primitives style themselves. Call sites are what these rules govern.
    // Raw colors and inline styles stay banned here too.
    files: ["src/components/ui/**"],
    rules: {
      "shadcn/no-restyle": "off",
      "shadcn/no-arbitrary-values": "off",
      "shadcn/require-static-classes": "off",
    },
  },
]);

export default eslintConfig;
