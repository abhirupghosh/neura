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
    },
  },
]);

export default eslintConfig;
