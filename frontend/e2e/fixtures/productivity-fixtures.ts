/**
 * Synthetic `/api/proxy/productivity/**` responses for the visual spec
 * (`e2e/productivity-visual.spec.ts`). Shapes follow API contract v1 and its
 * "clarifications" section in `docs/projects/032-productivity-dashboard/spec.md`.
 *
 * Deliberately production-scale, because that is where dashboards break:
 * ~3k / 1k / 1.6k human prompts over 92 days, hourly series, dozens of repos
 * (some with long names), long prompt previews, 7-digit character counts.
 *
 * Deterministic: a seeded PRNG and a fixed "now", so screenshots are stable
 * run to run.
 */

import type { Route } from "@playwright/test";

import { insightExamples, insights, themes, thinInsight } from "./productivity-insight-fixtures";

export const NOW = Date.UTC(2026, 8, 24, 9, 0, 0); // 2026-09-24T09:00Z
const HOUR = 3_600_000;
const DAY = 24 * HOUR;
const SPAN_DAYS = 92;

export const PEOPLE = [
  {
    user_id: "7f3a9c21-4b1e-4c55-9d0a-abhirup00001",
    email: "abhirup.ghosh@abhirupghosh.com",
    display_name: "Abhirup Ghosh",
    github_login: "abhirupghosh",
    target: 3000,
    avgChars: 240,
    // Late-evening IST heavy (UTC hours).
    peak: [4, 9, 16, 19],
  },
  {
    user_id: "a91d0e57-2c3f-4f18-8b6e-jordan0000002",
    email: "jordan@abhirupghosh.com",
    display_name: "Jordan Lee",
    github_login: "jordanlee",
    target: 1000,
    avgChars: 130,
    peak: [5, 8, 11],
  },
  {
    user_id: "c4b8e2f0-9a7d-4e21-a3c6-sam0003",
    email: "sam@abhirupghosh.com",
    // No display name: exercises the email-prefix fallback.
    display_name: null,
    github_login: null,
    target: 1600,
    avgChars: 410,
    peak: [7, 10, 14, 17],
  },
] as const;

export const OWN_ID = PEOPLE[0].user_id;

// ---------------------------------------------------------------------------
// PRNG + the hourly cube every endpoint aggregates from
// ---------------------------------------------------------------------------

function mulberry32(seed: number) {
  let a = seed;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

interface HourCell {
  user: string;
  t: number; // UTC ms, hour start
  prompts: number;
}

function buildCube(): HourCell[] {
  const cells: HourCell[] = [];
  const start = NOW - SPAN_DAYS * DAY;
  PEOPLE.forEach((p, pi) => {
    const rnd = mulberry32(1000 + pi * 97);
    const raw: { t: number; w: number }[] = [];
    for (let t = start; t < NOW; t += HOUR) {
      const d = new Date(t);
      const dow = d.getUTCDay();
      const h = d.getUTCHours();
      const weekend = dow === 0 || dow === 6 ? 0.25 : 1;
      const hourW = p.peak.reduce((acc, c) => acc + Math.exp(-((h - c) ** 2) / 6), 0);
      const offDay = rnd() < 0.08 ? 0 : 1; // the odd day off
      const burst = rnd() < 0.03 ? 3 : 1;
      raw.push({ t, w: weekend * hourW * offDay * burst * (0.4 + rnd()) });
    }
    const total = raw.reduce((a, r) => a + r.w, 0);
    for (const r of raw) {
      const prompts = Math.round((r.w / total) * p.target);
      cells.push({ user: p.user_id, t: r.t, prompts });
    }
  });
  return cells;
}

const CUBE = buildCube();

/** Per-hour metric values derived from the prompt count (additive metrics only). */
function hourMetrics(c: HourCell): Record<string, number> {
  const p = PEOPLE.find((x) => x.user_id === c.user)!;
  const n = c.prompts;
  const engaged = n ? Math.min(60, 5 + n * 3.2) : 0;
  const steered = engaged * 3.4;
  return {
    human_prompts: n,
    slash_commands: Math.round(n * 0.12),
    prompt_chars: Math.round(n * p.avgChars),
    prompt_words: Math.round((n * p.avgChars) / 5.6),
    distinct_sessions_steered: n ? Math.max(1, Math.round(n / 3)) : 0,
    sessions_started_steered: n ? Math.round(n / 7) : 0,
    engaged_minutes: engaged,
    agent_minutes_steered: steered,
    agent_minutes_background: steered * 0.6,
    agent_run_minutes_after_prompts: n * 4.1,
    human_wait_minutes: n * 1.7,
    peak_concurrent_steered: n ? Math.min(6, 1 + Math.floor(n / 3)) : 0,
    parallel_minutes_2plus: n > 2 ? Math.min(60, n * 6) : 0,
    subagent_runs: Math.round(n * 0.3),
    headless_runs: Math.round(n * 0.08),
    agent_questions_asked: Math.round(n * 0.09),
    agent_questions_answered: Math.round(n * 0.08),
    question_answer_minutes: n * 0.2,
    prs_opened: n > 4 ? 1 : 0,
    prs_merged: n > 5 ? 1 : 0,
    merged_lines_changed: n > 5 ? n * 180 : 0,
    merged_pr_comments_received: n > 5 ? 3 : 0,
    issues_opened: n > 7 ? 1 : 0,
  };
}

function derived(b: Record<string, number>): Record<string, number | null> {
  const engH = (b.engaged_minutes ?? 0) / 60;
  const agentH = ((b.agent_minutes_steered ?? 0) + (b.agent_minutes_background ?? 0)) / 60;
  const prompts = b.human_prompts ?? 0;
  return {
    engaged_hours: round(engH, 2),
    agent_hours_total: round(agentH, 2),
    avg_prompt_chars: prompts ? round((b.prompt_chars ?? 0) / prompts, 1) : null,
    prompts_per_engaged_hour: engH ? round(prompts / engH, 1) : null,
    agent_hours_per_engaged_hour: engH ? round(agentH / engH, 2) : null,
    avg_wait_between_turns_min: prompts ? round((b.human_wait_minutes ?? 0) / prompts, 1) : null,
    // Project 033 metrics: deterministic, bounded, and null where a bucket
    // has no prompts (so the line chart shows gaps like the backend would).
    clarity_score: prompts ? round(40 + ((prompts * 7) % 30), 0) : null,
    verification_rate: prompts ? round(10 + ((prompts * 3) % 25), 1) : null,
    satisfied_rate: prompts ? round(35 + ((prompts * 5) % 35), 1) : null,
    confirmed_failure_modes: prompts ? Math.round(prompts / 40) : 0,
    preventable_comment_share: b.prs_opened ? round(20 + ((prompts * 11) % 30), 1) : null,
    review_comments_per_pr: b.prs_opened ? round((b.merged_pr_comments_received ?? 0) / b.prs_opened, 2) : null,
  };
}

export function round(v: number, d: number) {
  const f = 10 ** d;
  return Math.round(v * f) / f;
}

// ---------------------------------------------------------------------------
// Query helpers
// ---------------------------------------------------------------------------

const TZ_OFFSET_MIN: Record<string, number> = {
  UTC: 0,
  "Asia/Kolkata": 330,
  "Asia/Singapore": 480,
  "Europe/London": 60,
  "Europe/Berlin": 120,
  "America/New_York": -240,
  "America/Los_Angeles": -420,
};

export function scopeIds(url: URL, admin: boolean): string[] {
  const raw = url.searchParams.get("user_ids");
  if (!admin || !raw) return [OWN_ID];
  if (raw === "all") return PEOPLE.map((p) => p.user_id);
  return raw.split(",").filter((id) => PEOPLE.some((p) => p.user_id === id));
}

function windowOf(url: URL): { from: number; to: number } {
  const f = url.searchParams.get("from");
  const t = url.searchParams.get("to");
  return {
    from: f ? Date.parse(f) : NOW - 30 * DAY,
    to: t ? Math.min(Date.parse(t), NOW) : NOW,
  };
}

function cellsFor(url: URL, admin: boolean): HourCell[] {
  const ids = new Set(scopeIds(url, admin));
  const { from, to } = windowOf(url);
  return CUBE.filter((c) => ids.has(c.user) && c.t >= from && c.t < to);
}

function isoWithOffset(ms: number, offsetMin: number): string {
  const local = new Date(ms + offsetMin * 60_000);
  const base = local.toISOString().slice(0, 19);
  if (offsetMin === 0) return `${base}Z`;
  const sign = offsetMin > 0 ? "+" : "-";
  const abs = Math.abs(offsetMin);
  return `${base}${sign}${String(Math.floor(abs / 60)).padStart(2, "0")}:${String(abs % 60).padStart(2, "0")}`;
}

function bucketStart(ms: number, grain: string, offsetMin: number): number {
  const local = ms + offsetMin * 60_000;
  let b: number;
  if (grain === "hour") b = Math.floor(local / HOUR) * HOUR;
  else {
    b = Math.floor(local / DAY) * DAY;
    if (grain === "week") {
      const dow = (new Date(b).getUTCDay() + 6) % 7; // Monday start
      b -= dow * DAY;
    }
  }
  return b - offsetMin * 60_000;
}

// ---------------------------------------------------------------------------
// Endpoint payloads
// ---------------------------------------------------------------------------

export function capabilities(admin: boolean) {
  return { user_id: OWN_ID, is_admin: admin, can_view_others: admin };
}

export function people(admin: boolean) {
  const list = admin ? PEOPLE : PEOPLE.filter((p) => p.user_id === OWN_ID);
  return {
    people: list.map((p) => ({
      user_id: p.user_id,
      email: p.email,
      display_name: p.display_name,
      github_login: p.github_login,
      first_seen: new Date(NOW - 180 * DAY).toISOString(),
      last_seen: new Date(NOW - 2 * HOUR).toISOString(),
    })),
  };
}

export function metricsCatalogue() {
  return CATALOGUE;
}

export function summary(url: URL, admin: boolean) {
  const cells = cellsFor(url, admin);
  const { from, to } = windowOf(url);
  const ids = scopeIds(url, admin);
  return {
    from: new Date(from).toISOString(),
    to: new Date(to).toISOString(),
    freshness: { computed_through: new Date(NOW - HOUR).toISOString() },
    people: ids.map((id, i) => {
      const mine = cells.filter((c) => c.user === id);
      const tot: Record<string, number> = {};
      for (const c of mine) for (const [k, v] of Object.entries(hourMetrics(c))) tot[k] = (tot[k] ?? 0) + v;
      const days = new Set(mine.filter((c) => c.prompts > 0).map((c) => Math.floor(c.t / DAY))).size;
      const p = PEOPLE.find((x) => x.user_id === id)!;
      const prompts = tot.human_prompts ?? 0;
      const engaged = (tot.engaged_minutes ?? 0) / 60;
      const agent = ((tot.agent_minutes_steered ?? 0) + (tot.agent_minutes_background ?? 0)) / 60;
      const gh = p.github_login !== null;
      const merged = tot.prs_merged ?? 0;
      return {
        user_id: id,
        email: p.email,
        metrics: {
          active_days: days,
          human_prompts: prompts,
          prompts_per_active_day: days ? prompts / days : null,
          slash_commands: tot.slash_commands,
          prompt_chars_median: Math.round(p.avgChars * 0.62),
          prompt_chars_mean: p.avgChars + 0.37,
          prompt_chars_p90: p.avgChars * 3.1,
          prompt_words_median: Math.round((p.avgChars * 0.62) / 5.6),
          prompts_over_500_chars_pct: 7.8 + i * 6.13,
          prompts_under_20_chars_pct: 21.456 - i * 4,
          total_chars_typed: tot.prompt_chars,
          steered_sessions: tot.sessions_started_steered,
          steered_sessions_per_active_day: days ? tot.sessions_started_steered / days : null,
          prompts_per_session_median: 4 + i,
          prompts_per_session_mean: 7.2345 + i,
          prompts_per_session_p90: 19 + i * 3,
          subagent_runs: tot.subagent_runs,
          headless_agent_runs: tot.headless_runs,
          agent_run_per_prompt_median_min: 2.8333 + i,
          agent_run_per_prompt_p90_min: 14.61 + i * 5,
          human_wait_median_min: 1.2 + i * 0.9,
          human_wait_p75_min: 6.47 + i,
          engaged_hours: engaged,
          engaged_hours_per_active_day: days ? engaged / days : null,
          agent_hours_all_sessions: agent,
          agent_hours_per_engaged_hour: engaged ? agent / engaged : null,
          agent_questions_asked: tot.agent_questions_asked,
          questions_per_100_prompts: prompts ? (tot.agent_questions_asked / prompts) * 100 : null,
          questions_answered_pct: tot.agent_questions_asked
            ? (tot.agent_questions_answered / tot.agent_questions_asked) * 100
            : null,
          question_answer_latency_median_min: 0.75 + i,
          picked_first_option_pct: 61.9 - i * 11,
          plan_approvals: Math.round((tot.agent_questions_asked ?? 0) * 0.2),
          prs_opened: gh ? tot.prs_opened : null,
          prs_merged: gh ? merged : null,
          prs_merged_per_active_day: gh && days ? merged / days : null,
          median_hours_to_merge: gh ? 18.26 + i * 30 : null,
          merged_lines_changed: gh ? tot.merged_lines_changed : null,
          comments_per_pr_mean: gh ? 2.567 : null,
          review_threads_per_pr_mean: gh ? 1.1 : null,
          reviews_per_pr_mean: gh ? 1.8 : null,
          agent_marked_prs_pct: gh ? 88.2 : null,
          issues_opened: gh ? tot.issues_opened : null,
          prs_reviewed_for_others: gh ? 23 + i * 9 : null,
          merged_prs_per_engaged_hour: gh && engaged ? merged / engaged : null,
          prompts_per_merged_pr: gh && merged ? prompts / merged : null,
        },
      };
    }),
  };
}

export function timeseries(url: URL, admin: boolean) {
  const grain = url.searchParams.get("grain") ?? "day";
  const tz = url.searchParams.get("tz") ?? "UTC";
  const off = TZ_OFFSET_MIN[tz] ?? 0;
  const group = url.searchParams.get("group") === "all" ? "all" : "user";
  const metrics = (url.searchParams.get("metrics") ?? "").split(",").filter(Boolean);
  const cells = cellsFor(url, admin);
  const { from, to } = windowOf(url);
  const bucketList: number[] = [];
  for (let b = bucketStart(from, grain, off); b < to; ) {
    bucketList.push(b);
    b = grain === "hour" ? b + HOUR : grain === "week" ? b + 7 * DAY : b + DAY;
  }
  const groups = group === "all" ? ["ALL"] : scopeIds(url, admin);
  const series = [];
  for (const g of groups) {
    const acc = new Map<number, Record<string, number>>();
    for (const b of bucketList) acc.set(b, {});
    for (const c of cells) {
      if (g !== "ALL" && c.user !== g) continue;
      const b = bucketStart(c.t, grain, off);
      const slot = acc.get(b);
      if (!slot) continue;
      for (const [k, v] of Object.entries(hourMetrics(c))) {
        slot[k] = k === "peak_concurrent_steered" ? Math.max(slot[k] ?? 0, v) : (slot[k] ?? 0) + v;
      }
    }
    for (const m of metrics) {
      series.push({
        user_id: g,
        metric: m,
        points: bucketList.map((b) => {
          const slot = acc.get(b)!;
          const v = m in slot || !(m in derived(slot)) ? (slot[m] ?? 0) : derived(slot)[m];
          return { t: isoWithOffset(b, off), v: typeof v === "number" ? round(v, 2) : v };
        }),
      });
    }
  }
  return { grain, series };
}

export const REPOS = [
  "neura",
  "neura-frontend",
  "platform",
  "agent-skills",
  "design-system-schema",
  "neura-worktrees/productivity-dashboard",
  "gbrain",
  "pepper",
  "infra-terraform-dev-boxes",
  "neura-telemetry-daemon",
  "codex-e2e-harness",
  "sales-vertical-enrichment-neuron-experimental-v2",
  "dotfiles",
  "linear-webhook-relay",
  "marketing-site",
  "ouros",
  "repobox",
  "notion-ingest",
  "slack-block-kit-renderer",
  "mcp-servers",
  "bugbot",
  "gitnexus",
  "research-notebooks",
  "ios-app",
  "session-mining-compounding",
  "",
];

export const TOOLS = ["claude_code", "codex", "grok", "cursor"];

export function breakdown(url: URL, admin: boolean) {
  const dim = url.searchParams.get("dim") ?? "repo";
  const tz = url.searchParams.get("tz") ?? "UTC";
  const off = TZ_OFFSET_MIN[tz] ?? 0;
  const cells = cellsFor(url, admin);
  const rows: { user_id: string; key: string; metrics: Record<string, number | null> }[] = [];
  const byUser = new Map<string, HourCell[]>();
  for (const c of cells) byUser.set(c.user, [...(byUser.get(c.user) ?? []), c]);

  for (const [user, list] of byUser) {
    const total = list.reduce((a, c) => a + c.prompts, 0);
    const p = PEOPLE.find((x) => x.user_id === user)!;
    if (dim === "weekday_hour" || dim === "hour_of_day") {
      const acc = new Map<string, number>();
      for (const c of list) {
        const d = new Date(c.t + off * 60_000);
        const hh = String(d.getUTCHours()).padStart(2, "0");
        const key = dim === "weekday_hour" ? `${d.getUTCDay()}:${hh}` : hh;
        acc.set(key, (acc.get(key) ?? 0) + c.prompts);
      }
      for (const [key, prompts] of acc) {
        if (prompts) rows.push({ user_id: user, key, metrics: { prompts, chars: prompts * p.avgChars } });
      }
    } else if (dim === "length_bucket") {
      const shares = [0.18, 0.22, 0.24, 0.17, 0.12, 0.05, 0.02];
      const labels = ["a. <20 chars", "b. 20-79", "c. 80-199", "d. 200-499", "e. 500-1499", "f. 1.5k-5k", "g. 5k+"];
      labels.forEach((key, i) =>
        rows.push({ user_id: user, key, metrics: { prompts: Math.round(total * shares[i]) } }),
      );
    } else if (dim === "question_tool") {
      const asked = Math.round(total * 0.09);
      const tools = ["AskUserQuestion", "ExitPlanMode", "request_user_input", "ask_user_question"];
      const shares = [0.55, 0.2, 0.15, 0.1];
      tools.forEach((key, i) => {
        const a = Math.round(asked * shares[i]);
        rows.push({
          user_id: user,
          key,
          metrics: { asked: a, answered: Math.round(a * 0.9), rejected: Math.round(a * 0.04), median_latency_min: 1.3 },
        });
      });
    } else if (dim === "tool") {
      const shares = [0.62, 0.3, 0.05, 0.03];
      TOOLS.forEach((key, i) => {
        const prompts = Math.round(total * shares[i]);
        rows.push({
          user_id: user,
          key,
          metrics: {
            prompts,
            sessions: Math.round(prompts / 6),
            agent_hours: prompts * 0.21,
            chars: prompts * p.avgChars,
            all_sessions: Math.round(prompts / 2),
          },
        });
      });
    } else if (dim === "session_class") {
      for (const key of ["interactive", "subagent_session", "headless_agent", "guardian_review"]) {
        rows.push({ user_id: user, key, metrics: { sessions: Math.round(total / 9), prompts: Math.round(total / 4) } });
      }
    } else {
      // repo: long-tail distribution across dozens of repos.
      const rnd = mulberry32(user.length * 31 + 7);
      const weights = REPOS.map((_, i) => (1 / (i + 1)) ** 1.1 * (0.5 + rnd()));
      const sum = weights.reduce((a, b) => a + b, 0);
      REPOS.forEach((key, i) => {
        const prompts = Math.round((total * weights[i]) / sum);
        if (!prompts) return;
        rows.push({
          user_id: user,
          key,
          metrics: {
            prompts,
            sessions: Math.max(1, Math.round(prompts / 6.3)),
            agent_hours: prompts * 0.2137,
            prs_merged: p.github_login ? Math.round(prompts / 40) : null,
            chars: prompts * p.avgChars * 7,
            all_sessions: Math.round(prompts / 2),
          },
        });
      });
    }
  }
  return { dim, rows };
}

const PREVIEWS = [
  "Implement the productivity dashboard frontend against contract v1 in docs/projects/032-productivity-dashboard/spec.md. Use the shared chart kit, keep every filter in the URL, and make sure non-admins can never send a foreign user id — the backend 403s but the UI should not even try. Also add vitest coverage for the scope clamp.",
  "yes",
  "/commit-phase frontend dashboard pages",
  "Why does the heatmap render Sunday at the top? Our users think Monday-first. Check the parseWeekdayHour helper and the Postgres extract(dow) convention before changing anything.",
  "ok go ahead and push",
  "Look at https://github.com/abhirupghosh/neura/pull/391/files#diff-9f2c1a0b3e7d4c6a8b5e2f1d0c9b8a7e6f5d4c3b2a1908f7e6d5c4b3a2918070 — the reviewer says the rollup job double-counts hours that straddle DST. Reproduce with a failing test first.",
  "continue",
  "Refactor apps/web/src/components/very/deeply/nested/path/that/goes/on/and/on/ComponentWithAnExtremelyLongNameThatShouldWrap.tsx so it stops re-rendering on every keystroke",
];

export function pageOf<T>(items: T[], url: URL): { items: T[]; next_cursor: string | null } {
  const limit = Number(url.searchParams.get("limit") ?? 50);
  const cursor = Number(url.searchParams.get("cursor") ?? 0);
  const slice = items.slice(cursor, cursor + limit);
  return { items: slice, next_cursor: cursor + limit < items.length ? String(cursor + limit) : null };
}

function ownersFor(url: URL, admin: boolean): string[] {
  return scopeIds(url, admin);
}

export function prompts(url: URL, admin: boolean) {
  const owners = ownersFor(url, admin);
  const rnd = mulberry32(42);
  const items = Array.from({ length: 180 }, (_, i) => {
    const preview = PREVIEWS[i % PREVIEWS.length];
    return {
      id: `p-${i}`,
      user_id: owners[i % owners.length],
      session_id: `0b7f${(1000 + i).toString(16)}-6c1e-4d2a-9f3b-${String(i).padStart(12, "0")}`,
      ts: new Date(NOW - i * 37 * 60_000).toISOString(),
      tool: TOOLS[i % 3],
      repo: REPOS[i % 12] || null,
      chars: i % 9 === 0 ? 48_213 : preview.length,
      words: Math.round(preview.length / 5.5),
      agent_run_sec: i % 5 === 0 ? null : Math.round(rnd() * 5400),
      human_wait_sec: Math.round(rnd() * 900),
      preview,
    };
  });
  return pageOf(items, url);
}

export function questions(url: URL, admin: boolean) {
  const owners = ownersFor(url, admin);
  const qs = [
    "Should I move the shared chart primitives into components/charts or keep a productivity-local copy? Moving touches /transcripts/analytics.",
    "Approve plan?",
    "The migration will rewrite 4.2M rows in telemetry_fact_prompts. Run it now, schedule it for the nightly window, or split it into batches of 100k?",
  ];
  const items = Array.from({ length: 64 }, (_, i) => {
    const answered = i % 4 !== 3;
    return {
      id: `q-${i}`,
      user_id: owners[i % owners.length],
      session_id: `sess-${i}`,
      ts: new Date(NOW - i * 91 * 60_000).toISOString(),
      tool: ["AskUserQuestion", "ExitPlanMode", "request_user_input"][i % 3],
      repo: REPOS[i % 8] || null,
      question_preview: qs[i % 3],
      answered,
      answer_latency_sec: answered ? [12, 95, 4100, 38_000][i % 4] : null,
      answer_preview: answered
        ? ["Move them to components/charts", "Approved", "Split into batches of 100k and run tonight"][i % 3]
        : null,
      picked_first_option: answered ? i % 2 === 0 : null,
    };
  });
  return pageOf(items, url);
}

export function prs(url: URL, admin: boolean) {
  const owners = ownersFor(url, admin);
  const titles = [
    "feat(productivity): derive productivity facts hourly + backfill script",
    "fix(sales): qualify ambiguous run_id in list_recent_runs query",
    "docs: regenerate index",
    "refactor(telemetry): split the session-shape projector into per-source adapters so Codex, Claude Code and Grok transcripts share one normaliser",
  ];
  const states = ["merged", "merged", "open", "closed"] as const;
  const items = Array.from({ length: 75 }, (_, i) => {
    const state = states[i % 4];
    return {
      repo: `abhirupghosh/${REPOS[i % 12] || "neura"}`,
      number: 420 - i,
      title: titles[i % titles.length],
      url: `https://github.com/abhirupghosh/neura/pull/${420 - i}`,
      state,
      user_id: i % 7 === 6 ? null : owners[i % owners.length],
      author_login: i % 7 === 6 ? "dependabot[bot]" : "abhirupghosh",
      created_at: new Date(NOW - i * 20 * HOUR).toISOString(),
      merged_at: state === "merged" ? new Date(NOW - i * 20 * HOUR + 9 * HOUR).toISOString() : null,
      lines_changed: [12, 1840, 23_417, 356][i % 4],
      comments: i % 6,
      reviews: i % 3,
      agent_marked: i % 5 === 4 ? null : i % 2 === 0,
    };
  });
  return pageOf(items, url);
}

export function sessions(url: URL, admin: boolean) {
  const owners = ownersFor(url, admin);
  const classes = ["interactive", "claude_subagent_transcript", "headless_agent", "interactive_no_prompt", "guardian_review"];
  const items = Array.from({ length: 120 }, (_, i) => ({
    session_id: `9e2d${(4096 + i).toString(16)}-1a2b-4c3d-8e9f-${String(i).padStart(12, "0")}`,
    user_id: owners[i % owners.length],
    tool: TOOLS[i % 3],
    repo: REPOS[(i * 5) % REPOS.length] || null,
    session_class: classes[i % classes.length],
    started_at: new Date(NOW - i * 3 * HOUR).toISOString(),
    ended_at: new Date(NOW - i * 3 * HOUR + 47 * 60_000).toISOString(),
    human_prompts: i % 5 === 1 ? 0 : (i * 7) % 61,
    agent_minutes: [3.25, 47.5, 318.75, 1204.4][i % 4],
  }));
  return pageOf(items, url);
}

// ---------------------------------------------------------------------------
// Router
// ---------------------------------------------------------------------------

export type Scenario = "data" | "empty" | "error" | "loading";

/** Fulfil one intercepted productivity request for a given role + scenario. */
export async function fulfil(route: Route, admin: boolean, scenario: Scenario): Promise<void> {
  const url = new URL(route.request().url());
  const path = url.pathname.replace(/^\/api\/proxy\/productivity\/?/, "");
  const json = (body: unknown, status = 200) =>
    route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

  // Capability / people / catalogue always answer: the states under test are
  // the data panels, not the page chrome.
  if (path === "capabilities") return json(capabilities(admin));
  if (path === "people") return json(people(admin));
  if (path === "metrics") return json(metricsCatalogue());

  if (scenario === "loading") return; // never fulfilled: panels stay in skeleton
  if (scenario === "error") return json({ detail: "boom" }, 500);
  if (scenario === "empty") {
    if (path === "summary") return json({ from: "", to: "", freshness: { computed_through: null }, people: [] });
    if (path === "timeseries") return json({ grain: url.searchParams.get("grain") ?? "day", series: [] });
    if (path === "breakdown") return json({ dim: url.searchParams.get("dim"), rows: [] });
    if (path === "insights") return json(thinInsight(url));
    if (path === "themes") return json({ items: [] });
    return json({ items: [], next_cursor: null });
  }

  switch (path) {
    case "summary":
      return json(summary(url, admin));
    case "timeseries":
      return json(timeseries(url, admin));
    case "breakdown":
      return json(breakdown(url, admin));
    case "prompts":
      return json(prompts(url, admin));
    case "questions":
      return json(questions(url, admin));
    case "prs":
      return json(prs(url, admin));
    case "sessions":
      return json(sessions(url, admin));
    case "insights":
      return json(insights(url, admin));
    case "insights/examples":
      return json(insightExamples(url));
    case "themes":
      return json(themes());
    default:
      return json({ detail: "not found" }, 404);
  }
}

// Mirrors the backend `_CATALOGUE` (src/neura/server/api_productivity.py).
const CATALOGUE = {
  metrics: [
    ["human_prompts", "Human prompts", "count", "sum", "Messages a person typed, incl. slash commands."],
    ["slash_commands", "Slash commands", "count", "sum", "Human prompts that were slash commands."],
    ["prompt_chars", "Prompt characters", "chars", "sum", "Characters typed across human prompts."],
    ["prompt_words", "Prompt words", "count", "sum", "Words typed across human prompts."],
    ["distinct_sessions_steered", "Steered session-hours", "count", "sum", "Distinct sessions prompted in each hour, summed over the bucket's hours."],
    ["sessions_started_steered", "Steered sessions started", "count", "sum", "Sessions whose first human prompt falls in the bucket."],
    ["engaged_minutes", "Engaged minutes", "min", "sum", "Prompts merged into blocks while gaps <= 15 min, +5 min per block."],
    ["agent_minutes_steered", "Agent minutes (steered)", "min", "sum", "Distinct active minutes of steered sessions, summed per session."],
    ["agent_minutes_background", "Agent minutes (background)", "min", "sum", "Distinct active minutes of subagent, headless and unprompted sessions."],
    ["agent_run_minutes_after_prompts", "Agent run after prompts", "min", "sum", "Prompt to the session's last activity before the next prompt, summed."],
    ["human_wait_minutes", "Human wait", "min", "sum", "End of an agent run to the next prompt in the same session, summed."],
    ["peak_concurrent_steered", "Peak concurrent steered sessions", "count", "max", "Most steered sessions active in the same minute."],
    ["parallel_minutes_2plus", "Parallel minutes (2+)", "min", "sum", "Minutes with two or more steered sessions active."],
    ["subagent_runs", "Subagent runs", "count", "sum", "Subagent sessions spawned."],
    ["headless_runs", "Headless runs", "count", "sum", "Headless agent sessions."],
    ["agent_questions_asked", "Agent questions asked", "count", "sum", "Questions agents asked."],
    ["agent_questions_answered", "Agent questions answered", "count", "sum", "Questions paired with an answer."],
    ["question_answer_minutes", "Question answer minutes", "min", "sum", "Minutes from question to answer, summed."],
    ["prs_opened", "PRs opened", "count", "sum", "Pull requests opened."],
    ["prs_merged", "PRs merged", "count", "sum", "Pull requests merged."],
    ["merged_lines_changed", "Merged lines changed", "count", "sum", "Additions plus deletions across merged PRs."],
    ["merged_pr_comments_received", "Merged PR comments received", "count", "sum", "Comments on merged PRs."],
    ["issues_opened", "Issues opened", "count", "sum", "GitHub issues opened."],
    ["engaged_hours", "Engaged hours", "hours", "sum", "Engaged minutes / 60."],
    ["agent_hours_total", "Agent hours (total)", "hours", "sum", "Steered plus background agent minutes / 60."],
    ["avg_prompt_chars", "Avg prompt characters", "chars", "ratio", "Prompt characters / human prompts."],
    ["prompts_per_engaged_hour", "Prompts per engaged hour", "ratio", "ratio", "Human prompts / engaged hours."],
    ["agent_hours_per_engaged_hour", "Agent hours per engaged hour", "ratio", "ratio", "Leverage: agent hours / engaged hours."],
    ["avg_wait_between_turns_min", "Avg wait between turns", "min", "ratio", "Human wait minutes / prompts."],
    // Project 033 (insights-ui.md, "Timeseries catalogue additions").
    ["clarity_score", "Prompt clarity score", "score", "mean", "Estimated. Mean clarity score (0-100) of human prompts."],
    ["verification_rate", "Prompts saying how to verify", "pct", "mean", "Estimated. Share of prompts that say how to check the work."],
    ["satisfied_rate", "Sessions ending satisfied", "pct", "mean", "Estimated. Satisfied sessions / sessions with a clear outcome."],
    ["confirmed_failure_modes", "Confirmed failure modes", "count", "sum", "Failure modes confirmed by rules."],
    ["preventable_comment_share", "Preventable review comments", "pct", "mean", "Estimated. Share of linked review comments a clearer prompt would likely have avoided."],
    ["review_comments_per_pr", "Review comments per PR", "ratio", "mean", "Review comments received per PR."],
  ].map(([key, label, unit, aggregation, description]) => ({ key, label, unit, aggregation, description })),
};
