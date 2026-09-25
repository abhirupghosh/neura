/**
 * Synthetic `/api/productivity/{insights, insights/examples, themes}`
 * responses (project 033) for the productivity visual spec. Shapes follow
 * `docs/projects/033-prompt-quality-and-rework/insights-ui.md`.
 *
 * Deterministic and realistic: long prompts next to one-word prompts,
 * long file paths, rows under the n >= 5 threshold, a "not linked" cause.
 */

import { NOW, REPOS, TOOLS, pageOf, round, scopeIds } from "./productivity-fixtures";

const HOUR = 3_600_000;
const DAY = 24 * HOUR;

type Row = [key: string, label: string, value: number, n: number];

const ROWS: Record<string, Row[]> = {
  "clarity:coverage": [
    ["names_components", "Names the parts to change", 71.4, 812],
    ["gives_context", "Gives context", 63.2, 812],
    ["states_constraints", "States constraints", 41.8, 812],
    ["states_done_criteria", "Says what done looks like", 33.9, 812],
    ["says_how_to_verify", "Says how to verify", 18.1, 812],
  ],
  "clarity:impact": [
    ["says_how_to_verify", "Says how to verify", 71.0, 96],
    ["states_done_criteria", "Says what done looks like", 64.5, 131],
    ["states_constraints", "States constraints", 58.2, 170],
    ["names_components", "Names the parts to change", 52.7, 301],
    ["gives_context", "Gives context", 49.9, 4],
  ],
  "clarity:task_type": [
    ["bugfix", "Bug fix", 61, 214],
    ["feature", "New feature", 54, 301],
    ["refactor", "Refactor", 49, 88],
    ["investigation", "Investigation / question", 38, 176],
    ["ops", "Ops and deploys", 33, 33],
  ],
  "sessions:outcomes": [
    ["satisfied", "Satisfied", 47.6, 190],
    ["partial", "Partly done", 21.9, 88],
    ["not", "Not done", 11.2, 45],
    ["abandoned", "Abandoned", 8.7, 35],
    ["unclear", "Unclear", 10.6, 42],
  ],
  "sessions:failure_modes": [
    ["wrong_scope", "Changed more than asked", 14, 14],
    ["tests_not_run", "Finished without running tests", 11, 11],
    ["loop", "Repeated the same fix", 7, 7],
    ["lost_context", "Lost track of earlier instructions", 5, 5],
    ["wrong_file", "Edited the wrong file", 3, 3],
  ],
  "sessions:by_clarity": [
    ["satisfied", "Satisfied", 61.2, 66],
    ["partial", "Partly done", 19.4, 21],
    ["not", "Not done", 8.3, 9],
    ["abandoned", "Abandoned", 4.6, 5],
    ["unclear", "Unclear", 6.5, 7],
  ],
  "review:causes": [
    ["implementation_slip", "Implementation slip", 38.5, 57],
    ["spec_gap", "Spec gap", 22.3, 33],
    ["verification_gap", "Verification gap", 16.9, 25],
    ["context_gap", "Context gap", 8.1, 12],
    ["not_linked", "Not linked to a session", 14.2, 21],
  ],
  "review:preventable": [
    ["requirement", "A requirement", 31.0, 42],
    ["verification", "How to verify", 24.4, 33],
    ["constraint", "A constraint", 17.8, 24],
    ["context", "Context about the codebase", 9.6, 13],
  ],
  "review:themes": [
    ["theme-null-neura-py", "Optional values used without a check in src/neura/*.py", 9, 9],
    ["theme-tests-frontend", "UI changes land without tests in frontend/src/*.tsx", 7, 7],
    ["theme-sql-telemetry", "Ambiguous columns in telemetry SQL", 5, 5],
    ["theme-async-server", "Blocking calls inside async handlers", 3, 3],
  ],
};

const HEADLINES: Record<string, { value: number; unit: "pct" | "score"; label: string; team: number }> = {
  clarity: { value: 54, unit: "score", label: "average clarity score", team: 51 },
  sessions: { value: 47.6, unit: "pct", label: "of sessions ended satisfied", team: 44.1 },
  review: { value: 34.8, unit: "pct", label: "of review comments likely preventable by the prompt", team: 31.2 },
};

const TAKEAWAYS: Record<string, string> = {
  "clarity:coverage": "Your prompts say how to verify 18% of the time; sessions that do end satisfied 1.6× as often.",
  "clarity:impact": "Saying how to verify has the biggest lift: 1.6× more sessions end satisfied when most prompts do it.",
  "clarity:task_type": "Investigation prompts score lowest (38); bug-fix prompts score highest (61).",
  "sessions:outcomes": "About half of your sessions end satisfied; 9% are abandoned.",
  "sessions:failure_modes": "The most common confirmed issue is changing more than asked (14 sessions).",
  "sessions:by_clarity": "Your clearest third of sessions end satisfied 61% of the time, against 34% for the least clear third.",
  "review:causes": "Most comments are implementation slips; spec gaps are next (22%).",
  "review:preventable": "Stating the requirement up front would likely have avoided 31% of these comments.",
  "review:themes": "4 recurring themes. The top one, optional values without a check, came up on 9 comments.",
};

const BY_CLARITY_BOTTOM = [34.1, 24.8, 18.9, 12.5, 9.7];
const LIFTS = [1.6, 1.4, 1.2, 1.1, null];

export function insights(url: URL, admin: boolean) {
  const panel = url.searchParams.get("panel") ?? "clarity";
  const lens = url.searchParams.get("lens") ?? "coverage";
  const compare = url.searchParams.get("compare") ?? "none";
  const scale = scopeIds(url, admin).length;
  const rows = ROWS[`${panel}:${lens}`] ?? [];
  const h = HEADLINES[panel] ?? HEADLINES.clarity;
  const confirmed = lens === "failure_modes";
  const thirds = compare === "thirds";
  return {
    panel,
    lens,
    compare,
    estimated: !confirmed,
    n: ({ clarity: 812, sessions: 400, review: 148 } as Record<string, number>)[panel] * scale,
    enough_data: true,
    headline: { value: h.value, unit: h.unit, label: h.label, team_median: compare === "team" ? h.team : null },
    takeaway: TAKEAWAYS[`${panel}:${lens}`] ?? null,
    rows: rows.map(([key, label, value, n], i) => ({
      key,
      label,
      value,
      n: n * scale,
      compare_value:
        lens === "by_clarity"
          ? BY_CLARITY_BOTTOM[i]
          : thirds
            ? Math.max(0, round(value * 0.62 - (i % 2) * 3, 1))
            : compare === "team"
              ? round(value * (0.85 + (i % 3) * 0.1), 1)
              : null,
      team_median: compare === "team" ? round(value * (0.85 + (i % 3) * 0.1), 1) : null,
      lift: lens === "impact" ? LIFTS[i] : null,
      estimated: !confirmed,
    })),
  };
}

const LONG_PROMPT = `Fix the heatmap in frontend/src/components/charts/heatmap.tsx so the week starts on Monday.

Context: parseWeekdayHour in src/neura/server/api_productivity.py maps Postgres extract(dow) (Sunday = 0) straight onto rows, so Sunday renders at the top. People read the week Monday-first.

Constraints: don't touch the API response shape; rotate on the frontend. Keep the colour scale.

Done when: Monday is the first row for every timezone in the tz picker, and the tooltip names the right weekday.

Verify: run npx vitest run src/components/charts and the productivity visual spec, then look at the patterns tab at 390px.`;

const SHORT_PROMPTS = ["continue", "ok go ahead and push", "why is this failing", "fix the tests"];

const OUTCOMES = new Set(["satisfied", "partial", "not", "abandoned", "unclear"]);

export function insightExamples(url: URL) {
  const panel = url.searchParams.get("panel") ?? "clarity";
  const lens = url.searchParams.get("lens") ?? "coverage";
  const key = url.searchParams.get("key") ?? "";
  const desc = url.searchParams.get("order") === "desc";
  if (panel === "clarity") {
    const items = Array.from({ length: 23 }, (_, i) => {
      // asc: lowest scoring (short, missing the habit) first; desc: the reverse.
      const good = desc ? i % 3 !== 2 : i % 3 === 2;
      const text = good ? LONG_PROMPT : SHORT_PROMPTS[i % SHORT_PROMPTS.length];
      const verifyAt = text.indexOf("Verify:");
      return {
        session_id: `0b7f${(2000 + i).toString(16)}-6c1e-4d2a-9f3b-${String(i).padStart(12, "0")}`,
        prompt_index: i % 4,
        ts: new Date(NOW - i * 5 * HOUR).toISOString(),
        tool: TOOLS[i % 3],
        repo: REPOS[i % 6] || "neura",
        text,
        spec_score: good ? 0.86 - (i % 5) * 0.02 : 0.08 + (i % 4) * 0.03,
        criteria: {
          names_components: good ? 0.94 : 0.12,
          states_done_criteria: good ? 0.88 : 0.05,
          says_how_to_verify: good ? 0.91 : 0.04,
          states_constraints: good ? 0.77 : 0.09,
          gives_context: good ? 0.82 : 0.33,
        },
        outcome: good ? "satisfied" : ["abandoned", "partial", "not", "unclear"][i % 4],
        task_type: ["bugfix", "feature", "investigation"][i % 3],
        text_truncated: i === 7,
        text_source: i === 4 ? "preview" : "events",
        highlights: good && verifyAt >= 0 ? [{ start: verifyAt, end: text.length, criterion: "says_how_to_verify" }] : null,
      };
    });
    return pageOf(items, url);
  }
  if (panel === "sessions") {
    const items = Array.from({ length: 14 }, (_, i) => ({
      session_id: `9e2d${(5000 + i).toString(16)}-1a2b-4c3d-8e9f-${String(i).padStart(12, "0")}`,
      ts: new Date(NOW - i * 7 * HOUR).toISOString(),
      tool: TOOLS[i % 3],
      repo: REPOS[i % 6] || "neura",
      outcome: OUTCOMES.has(key) ? key : "partial",
      outcome_confidence: 0.62 + (i % 4) * 0.08,
      first_prompt_preview: i % 2 ? LONG_PROMPT.slice(0, 420) : SHORT_PROMPTS[i % 4],
      failure_modes: lens === "failure_modes" ? [key] : i % 3 === 0 ? ["tests_not_run"] : [],
      prompts: 3 + ((i * 7) % 40),
      task_type: ["bugfix", "feature", "investigation"][i % 3],
      clarity: 22 + ((i * 13) % 60),
    }));
    return pageOf(items, url);
  }
  if (lens === "themes") {
    const all = themes().items;
    return { items: [all.find((t) => t.id === key) ?? all[0]], next_cursor: null };
  }
  const bodies = [
    "This will throw when `user` is None — the session lookup can miss for service tokens. Guard it or return 401.",
    "Please add a test for the DST boundary; the hourly rollup double-counts the repeated hour.",
    "nit: the column name `run_id` is ambiguous once you join `sales_runs`; qualify it.",
    "Why is this blocking the event loop? `requests.get` inside an async handler.",
  ];
  const titles = [
    "feat(productivity): insights API",
    "fix(sales): qualify run_id",
    "feat(telemetry): hourly rollup",
    "refactor(server): async handlers",
  ];
  const paths = [
    "src/neura/server/api_productivity.py",
    "src/neura/telemetry/rollup.py",
    "src/neura/sales/repo.py",
    "src/neura/server/webhooks.py",
  ];
  const missing = ["requirement", "verification", "constraint", "context"];
  const items = Array.from({ length: 18 }, (_, i) => ({
    comment_id: `rc-${i}`,
    ts: new Date(NOW - i * 11 * HOUR).toISOString(),
    pr: {
      repo: "abhirupghosh/neura",
      number: 410 - i,
      title: titles[i % 4],
      url: `https://github.com/abhirupghosh/neura/pull/${410 - i}`,
    },
    body_preview: bodies[i % 4],
    path: paths[i % 4],
    reviewer_kind: i % 3 === 0 ? "bot" : "human",
    class: "defect",
    cause: key || "spec_gap",
    preventable_p: key === "implementation_slip" ? 0.22 : 0.71,
    missing: key === "implementation_slip" ? "none" : missing[i % 4],
    originating_prompt_preview: key === "not_linked" || i % 5 === 4 ? null : ORIGINATING.slice(0, 160),
    originating_prompt: key === "not_linked" || i % 5 === 4 ? null : ORIGINATING,
    originating_prompt_at: key === "not_linked" || i % 5 === 4 ? null : new Date(NOW - i * 11 * HOUR - 3 * HOUR).toISOString(),
    originating_prompt_truncated: i === 1,
  }));
  return pageOf(items, url);
}

const ORIGINATING = `Add the /insights endpoint to src/neura/server/api_productivity.py following the contract in docs/projects/033-prompt-quality-and-rework/insights-ui.md.

Scope it like /summary (user_ids omitted means the caller). Return 422 for unknown lenses.`;

const NULL_DRAFT = `---
name: null-handling-neura
description: When editing src/neura/**/*.py, check Optional values before using them.
paths: ["src/neura/**/*.py"]
---

**Rule:** Check Optional values before using them; raise a typed error instead of letting None propagate.

**Why:** reviewers flagged this on 9 comments across 5 PRs in the last 90 days.

**Don't:**
\`\`\`python
user = await get_user(token)
return user.id
\`\`\`

**Do:**
\`\`\`python
user = await get_user(token)
if user is None:
    raise HTTPException(401)
return user.id
\`\`\`

**Check:** \`uv run pytest tests -k none\`

Evidence: #391, #402, #407`;

export function themes() {
  return {
    items: [
      {
        id: "theme-null-neura-py",
        title: "Optional values used without a check in src/neura/*.py",
        slip_type: "null_handling",
        path_area: "src/neura/*.py",
        n_comments: 9,
        n_prs: 5,
        n_authors: 2,
        addressed_rate: 0.78,
        preventable_share: 0.33,
        score: 6.4,
        last_seen: new Date(NOW - 2 * DAY).toISOString(),
        exemplars: [
          {
            comment_id: "rc-0",
            pr_url: "https://github.com/abhirupghosh/neura/pull/410",
            path: "src/neura/server/api_productivity.py",
            body_preview: "This will throw when `user` is None — the session lookup can miss for service tokens.",
          },
          {
            comment_id: "rc-4",
            pr_url: "https://github.com/abhirupghosh/neura/pull/402",
            path: "src/neura/sales/repo.py",
            body_preview: "`row` can be None here if the run was deleted between the two queries.",
          },
          {
            comment_id: "rc-8",
            pr_url: "https://github.com/abhirupghosh/neura/pull/391",
            path: "src/neura/telemetry/rollup.py",
            body_preview: "Guard `last_seen`: new users have no events yet.",
          },
        ],
        draft: { target: "claude_rule", path_glob: "src/neura/**/*.py", markdown: NULL_DRAFT },
      },
      {
        id: "theme-tests-frontend",
        title: "UI changes land without tests in frontend/src/*.tsx",
        slip_type: "tests_missing",
        path_area: "frontend/src/*.tsx",
        n_comments: 7,
        n_prs: 6,
        n_authors: 3,
        addressed_rate: 0.57,
        preventable_share: 0.71,
        score: 5.1,
        last_seen: new Date(NOW - 4 * DAY).toISOString(),
        exemplars: [
          {
            comment_id: "rc-1",
            pr_url: "https://github.com/abhirupghosh/neura/pull/409",
            path: "frontend/src/app/(dashboard)/productivity/page.tsx",
            body_preview: "Please add a vitest for the empty state.",
          },
        ],
        draft: {
          target: "prompt_habit",
          path_glob: "frontend/src/**/*.tsx",
          markdown:
            'When asking for a UI change, end the prompt with: "Add or update a vitest for the new state and run npx vitest run on the folder."',
        },
      },
      {
        id: "theme-sql-telemetry",
        title: "Ambiguous columns in telemetry SQL",
        slip_type: "sql_query",
        path_area: "src/neura/telemetry/*.py",
        n_comments: 5,
        n_prs: 3,
        n_authors: 1,
        addressed_rate: 1,
        preventable_share: 0.2,
        score: 3.2,
        last_seen: new Date(NOW - 9 * DAY).toISOString(),
        exemplars: [],
        draft: {
          target: "claude_rule",
          path_glob: "src/neura/telemetry/**/*.py",
          markdown: "Qualify every column with its table alias in joined queries.",
        },
      },
      {
        id: "theme-async-server",
        title: "Blocking calls inside async handlers",
        slip_type: "async_await",
        path_area: "src/neura/server/*.py",
        n_comments: 3,
        n_prs: 2,
        n_authors: 2,
        addressed_rate: 0.67,
        preventable_share: 0.1,
        score: 1.9,
        last_seen: new Date(NOW - 21 * DAY).toISOString(),
        exemplars: [],
        draft: {
          target: "claude_rule",
          path_glob: "src/neura/server/**/*.py",
          markdown: "Use httpx.AsyncClient, never requests, inside async handlers.",
        },
      },
    ],
  };
}

/** `/insights` when a scope has too little data (the "empty" scenario). */
export function thinInsight(url: URL) {
  return {
    panel: url.searchParams.get("panel"),
    lens: url.searchParams.get("lens"),
    compare: url.searchParams.get("compare"),
    estimated: true,
    n: 2,
    enough_data: false,
    headline: { value: null, unit: "pct", label: "", team_median: null },
    takeaway: null,
    rows: [],
  };
}
