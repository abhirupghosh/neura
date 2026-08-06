let meta = #{
    name: "design-unification-inventory",
    description: "Inventory design language assets and UI components from neura-frontend and neura-website for Neura unification",
    phases: [
        #{ title: "Inventory", detail: "Parallel fan-out across frontend and website design surfaces" },
        #{ title: "Synthesize", detail: "Merge inventories and write catalog into neura docs" },
    ],
    when_to_use: "When unifying Neura UI with neura-frontend/website design language",
};

let inventory_schema = #{
    "type": "object",
    "required": ["repo", "design_docs", "token_files", "asset_paths", "component_candidates", "notes"],
    "properties": #{
        "repo": #{ "type": "string" },
        "design_docs": #{
            "type": "array",
            "items": #{
                "type": "object",
                "required": ["path", "summary"],
                "properties": #{
                    "path": #{ "type": "string" },
                    "summary": #{ "type": "string" },
                },
            },
        },
        "token_files": #{ "type": "array", "items": #{ "type": "string" } },
        "asset_paths": #{
            "type": "array",
            "items": #{
                "type": "object",
                "required": ["path", "kind", "why"],
                "properties": #{
                    "path": #{ "type": "string" },
                    "kind": #{ "type": "string" },
                    "why": #{ "type": "string" },
                },
            },
        },
        "component_candidates": #{
            "type": "array",
            "maxItems": 40,
            "items": #{
                "type": "object",
                "required": ["path", "name", "relevance", "priority"],
                "properties": #{
                    "path": #{ "type": "string" },
                    "name": #{ "type": "string" },
                    "relevance": #{ "type": "string" },
                    "priority": #{ "type": "string" },
                },
            },
        },
        "notes": #{ "type": "string" },
    },
};

let fe_root = if args == () { () } else { args.frontend_root };
let web_root = if args == () { () } else { args.website_root };
let out_dir = if args == () { () } else { args.out_dir };
if fe_root == () || web_root == () || out_dir == () {
    pause("verification", "Pass args: frontend_root, website_root, out_dir absolute paths");
}

phase("Inventory");

let jobs = [];

let p1 = "";
p1 += "You are inventorying design language for Neura UI unification into Neura.\n";
p1 += "READ-ONLY. Repo root: " + fe_root + "\n";
p1 += "Tasks:\n";
p1 += "1. Find and read DESIGN.md / design docs under docs/design/, any brand guidelines.\n";
p1 += "2. Locate token/CSS files (neura-tokens.css, globals.css, tailwind config, components.json).\n";
p1 += "3. List public/assets worth copying (logos, favicons, illustrations) — paths only.\n";
p1 += "4. Identify RELEVANT UI components for an engineering ops app (pipeline, tabs, tables, buttons, inputs, badges, cards, chat, sidebar, empty states). Prefer shared primitives over domain-specific blocks.\n";
p1 += "5. Note package versions (next, react, tailwind, radix) from package.json.\n";
p1 += "Use list_dir, grep, read_file. Do not invent paths.\n";
p1 += "priority must be P0 (must share), P1 (strong), P2 (later).\n";
jobs.push(#{
    prompt: p1,
    label: "inv-frontend",
    capability_mode: "read-only",
    output_schema: inventory_schema,
});

let p2 = "";
p2 += "You are inventorying brand/marketing design assets for Neura UI unification into Neura.\n";
p2 += "READ-ONLY. Repo root: " + web_root + "\n";
p2 += "Tasks:\n";
p2 += "1. Find DESIGN.md, brand docs, tokens.css, styles/, assets/, framer/, sketches, prototypes.\n";
p2 += "2. List fun visual assets (logos, wordmarks, illustrations, texture, motion refs) with paths.\n";
p2 += "3. Note any design-system reference prototypes and token definitions.\n";
p2 += "4. Component candidates only if they are reusable web components/HTML patterns (not Framer-only noise).\n";
p2 += "5. Summarize aesthetic (typography, color, motion) from design docs you actually read.\n";
p2 += "Use list_dir, grep, read_file. Do not invent paths.\n";
p2 += "priority: P0/P1/P2.\n";
jobs.push(#{
    prompt: p2,
    label: "inv-website",
    capability_mode: "read-only",
    output_schema: inventory_schema,
});

let p3 = "";
p3 += "READ-ONLY scan of Neura frontend for comparison.\n";
p3 += "Repo root is the Neura worktree containing frontend/DESIGN.md and frontend/src/components.\n";
p3 += "Find: current DESIGN.md summary, ui/ primitive components list, token approach (tokens.generated.css), chat components.\n";
p3 += "List gaps vs a polished design language. Put gap notes in notes field.\n";
p3 += "repo field must be 'neura'.\n";
p3 += "component_candidates = existing neura components worth KEEPING during unification.\n";
jobs.push(#{
    prompt: p3,
    label: "inv-neura",
    capability_mode: "read-only",
    output_schema: inventory_schema,
});

let results = parallel(jobs);

phase("Synthesize");

let fe = ();
let web = ();
let neura = ();
if results.len() > 0 && results[0] != () && results[0].success { fe = results[0].output; }
if results.len() > 1 && results[1] != () && results[1].success { web = results[1].output; }
if results.len() > 2 && results[2] != () && results[2].success { neura = results[2].output; }

let synth = "";
synth += "Write a single markdown catalog file content for Neura design unification inventory.\n";
synth += "Output ONLY markdown (no fence). Sections:\n";
synth += "# Design unification inventory\n";
synth += "## Sources scanned\n## Design docs & tokens to import\n## Fun assets to copy\n";
synth += "## Component candidates (P0/P1/P2 tables)\n## Neura keep-list\n## Stack/version notes\n";
synth += "## Recommended import order\n## Open decisions for human\n";
synth += "Use ONLY this data (do not invent paths):\n\n";
synth += "FRONTEND:\n" + json_encode(fe) + "\n\n";
synth += "WEBSITE:\n" + json_encode(web) + "\n\n";
synth += "NEURA:\n" + json_encode(neura) + "\n";

let md = agent(synth, #{
    label: "synthesize-catalog",
    capability_mode: "read-only",
});

if md == () || !md.success || type_of(md.output) != "string" || md.output == "" {
    complete(#{
        ok: false,
        reason: "synthesis failed",
        frontend: fe,
        website: web,
        neura: neura,
    });
}

let path = write_scratch_file("design-unification-inventory.md", md.output);
log("Wrote inventory catalog to " + path);

complete(#{
    ok: true,
    catalog_path: path,
    catalog: md.output,
    frontend: fe,
    website: web,
    neura: neura,
});
